"""Deterministic tests for historical daily OHLCV ingestion, queries, and constraints."""

from collections.abc import Generator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import Base, create_db_engine, create_session_factory, get_db
from app.main import create_app
from app.market_data.adapter import NseBhavcopyAdapter, ProviderFetchError
from app.market_data.models import MarketObservation
from app.market_data.schemas import MarketDataIngestRequest
from app.market_data.service import UpstreamProviderError, ingest_daily_ohlcv
from app.provenance.models import NormalizedRecord, RawPayload, SourceRetrieval


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_market_data.db"
    engine = create_db_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    app = create_app(Settings(env="test", database_url="sqlite:///:memory:"))

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client


def _seed_security_and_source(client: TestClient, freshness_hours: int = 48) -> tuple[str, str]:
    company_id = client.post(
        "/api/v1/securities/companies",
        json={"legal_name": "Reliance Industries Limited", "common_name": "Reliance"},
    ).json()["id"]
    security_id = client.post(
        "/api/v1/securities",
        json={
            "company_id": company_id,
            "isin": "INE002A01018",
            "exchange": "NSE",
            "symbol": "RELIANCE",
            "series": "EQ",
        },
    ).json()["id"]
    source_id = client.post(
        "/api/v1/provenance/sources",
        json={
            "provider_name": "NSE Official EOD Bhavcopy",
            "source_type": "MARKET_DATA",
            "reference_url": "https://nsearchives.nseindia.com",
            "licensing_status": "restricted",
            "terms_reference": "NSE Data Sharing Policy for Research and Analysis",
            "expected_freshness_hours": freshness_hours,
        },
    ).json()["id"]
    return security_id, source_id


def test_valid_ohlcv_ingestion_provenance_and_idempotency(client: TestClient) -> None:
    security_id, source_id = _seed_security_and_source(client)
    recent_pub = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    csv_payload = (
        "SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,TOTTRDQTY,TIMESTAMP\n"
        "RELIANCE,EQ,1250.00,1268.50,1245.25,1262.10,4500120,01-DEC-2026\n"
        "RELIANCE,EQ,1263.00,1270.00,1255.00,1258.40,3900500,02-DEC-2026\n"
        "RELIANCE,EQ,1259.00,1275.00,1258.00,1272.00,5100000,04-DEC-2026\n"
    )

    first = client.post(
        "/api/v1/market-data/ingest",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "start_date": "2026-12-01",
            "end_date": "2026-12-04",
            "published_at": recent_pub,
            "source_reference": "https://nsearchives.nseindia.com/bhavcopy.csv",
            "raw_csv": csv_payload,
        },
    )
    assert first.status_code == 201
    ingest_data = first.json()
    assert ingest_data["inserted_bars"] == 3
    assert ingest_data["skipped_existing_bars"] == 0
    assert ingest_data["freshness_status"] == "fresh"

    # Provenance trace links normalized record back to raw CSV
    trace = client.get(f"/api/v1/provenance/records/{ingest_data['normalized_record_id']}")
    assert trace.status_code == 200
    assert trace.json()["raw_payload"]["raw_content"] == csv_payload

    # Idempotent repeat of the same range skips existing bars
    repeat = client.post(
        "/api/v1/market-data/ingest",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "start_date": "2026-12-01",
            "end_date": "2026-12-04",
            "published_at": recent_pub,
            "raw_csv": csv_payload,
        },
    )
    assert repeat.status_code == 201
    assert repeat.json()["inserted_bars"] == 0
    assert repeat.json()["skipped_existing_bars"] == 3

    # Query date range and verify missing weekday session (2026-12-03) is exposed, not fabricated
    query = client.get(
        "/api/v1/market-data/ohlcv",
        params={
            "security_id": security_id,
            "start_date": "2026-12-01",
            "end_date": "2026-12-04",
        },
    )
    assert query.status_code == 200
    q_data = query.json()
    assert q_data["currency"] == "INR"
    assert q_data["price_unit"] == "INR_PER_SHARE"
    assert q_data["adjustment_policy"] == "unadjusted"
    assert q_data["holiday_calendar_applied"] is False
    assert q_data["observed_sessions"] == 3
    assert q_data["unobserved_weekdays"] == ["2026-12-03"]
    assert [b["trading_date"] for b in q_data["bars"]] == [
        "2026-12-01",
        "2026-12-02",
        "2026-12-04",
    ]


def test_rejects_invalid_ohlc_negative_volume_and_non_positive_prices(client: TestClient) -> None:
    security_id, source_id = _seed_security_and_source(client)

    bad_ohlc = (
        "SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,TOTTRDQTY,TIMESTAMP\n"
        "RELIANCE,EQ,1250.00,1240.00,1235.00,1245.00,1000,2026-12-01\n"
    )
    r_ohlc = client.post(
        "/api/v1/market-data/ingest",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "start_date": "2026-12-01",
            "end_date": "2026-12-01",
            "raw_csv": bad_ohlc,
        },
    )
    assert r_ohlc.status_code == 422

    bad_price = (
        "SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,TOTTRDQTY,TIMESTAMP\n"
        "RELIANCE,EQ,0.00,1250.00,0.00,1245.00,1000,2026-12-01\n"
    )
    r_price = client.post(
        "/api/v1/market-data/ingest",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "start_date": "2026-12-01",
            "end_date": "2026-12-01",
            "raw_csv": bad_price,
        },
    )
    assert r_price.status_code == 422

    bad_vol = (
        "SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,TOTTRDQTY,TIMESTAMP\n"
        "RELIANCE,EQ,1250.00,1260.00,1240.00,1255.00,-5,2026-12-01\n"
    )
    r_vol = client.post(
        "/api/v1/market-data/ingest",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "start_date": "2026-12-01",
            "end_date": "2026-12-01",
            "raw_csv": bad_vol,
        },
    )
    assert r_vol.status_code == 422


def test_duplicate_bars_in_payload_handling(client: TestClient) -> None:
    security_id, source_id = _seed_security_and_source(client)

    identical_dup = (
        "TckrSymb,SctySrs,OpnPric,HghPric,LwPric,ClsPric,TtlTradgVol,TradDt\n"
        "RELIANCE,EQ,1250.00,1260.00,1245.00,1255.00,10000,2026-12-01\n"
        "RELIANCE,EQ,1250.00,1260.00,1245.00,1255.00,10000,2026-12-01\n"
    )
    r_ident = client.post(
        "/api/v1/market-data/ingest",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "start_date": "2026-12-01",
            "end_date": "2026-12-01",
            "raw_csv": identical_dup,
        },
    )
    assert r_ident.status_code == 201
    assert r_ident.json()["inserted_bars"] == 1
    assert r_ident.json()["duplicate_rows_in_payload"] == 1

    conflicting_dup = (
        "TckrSymb,SctySrs,OpnPric,HghPric,LwPric,ClsPric,TtlTradgVol,TradDt\n"
        "RELIANCE,EQ,1250.00,1260.00,1245.00,1255.00,10000,2026-12-02\n"
        "RELIANCE,EQ,1250.00,1260.00,1245.00,1259.00,10000,2026-12-02\n"
    )
    r_conflict = client.post(
        "/api/v1/market-data/ingest",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "start_date": "2026-12-02",
            "end_date": "2026-12-02",
            "raw_csv": conflicting_dup,
        },
    )
    assert r_conflict.status_code == 422


def test_provider_failure_and_stale_data_visibility(
    client: TestClient,
    db_session: Session,
) -> None:
    security_id, source_id = _seed_security_and_source(client, freshness_hours=12)

    class _FailingAdapter(NseBhavcopyAdapter):
        def fetch_csv(self, url: str, timeout_seconds: float = 15.0) -> str:
            raise ProviderFetchError("HTTP 503 from NSE archive")

    with pytest.raises(UpstreamProviderError):
        ingest_daily_ohlcv(
            db_session,
            MarketDataIngestRequest(
                security_id=security_id,
                data_source_id=source_id,
                start_date=date(2026, 12, 1),
                end_date=date(2026, 12, 1),
                source_reference="https://nsearchives.nseindia.com/down.csv",
            ),
            adapter=_FailingAdapter(),
        )

    # Failure is visible in ingestion-status
    status_items = client.get(
        "/api/v1/market-data/ingestion-status",
        params={"security_id": security_id},
    ).json()
    assert len(status_items) == 1
    assert status_items[0]["retrieval_status"] == "failed"
    assert status_items[0]["freshness_status"] == "failed"
    assert "503" in status_items[0]["error_detail"]

    # Historical backfill retrieved now is NOT falsely marked stale
    historical_pub = (datetime.now(UTC) - timedelta(hours=72)).isoformat()
    backfill_resp = client.post(
        "/api/v1/market-data/ingest",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "start_date": "2026-12-01",
            "end_date": "2026-12-01",
            "published_at": historical_pub,
            "raw_csv": (
                "SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,TOTTRDQTY,TIMESTAMP\n"
                "RELIANCE,EQ,1250.00,1260.00,1245.00,1255.00,10000,2026-12-01\n"
            ),
        },
    )
    assert backfill_resp.status_code == 201
    assert backfill_resp.json()["is_stale"] is False
    assert backfill_resp.json()["freshness_status"] == "fresh"

    # Genuinely delayed retrieval (retrieved_at > expected_freshness_hours ago) IS marked stale
    stale_retrieved = (datetime.now(UTC) - timedelta(hours=36)).isoformat()
    stale_resp = client.post(
        "/api/v1/market-data/ingest",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "start_date": "2026-12-02",
            "end_date": "2026-12-02",
            "retrieved_at": stale_retrieved,
            "published_at": historical_pub,
            "raw_csv": (
                "SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,TOTTRDQTY,TIMESTAMP\n"
                "RELIANCE,EQ,1255.00,1265.00,1250.00,1260.00,12000,2026-12-02\n"
            ),
        },
    )
    assert stale_resp.status_code == 201
    assert stale_resp.json()["is_stale"] is True
    assert stale_resp.json()["freshness_status"] == "stale"


def test_invalid_date_range_and_db_constraints(client: TestClient, db_session: Session) -> None:
    security_id, source_id = _seed_security_and_source(client)

    bad_range = client.get(
        "/api/v1/market-data/ohlcv",
        params={
            "security_id": security_id,
            "start_date": "2026-12-10",
            "end_date": "2026-12-01",
        },
    )
    assert bad_range.status_code == 422

    # Seed one valid bar via API to get valid provenance IDs
    ingest = client.post(
        "/api/v1/market-data/ingest",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "start_date": "2026-12-01",
            "end_date": "2026-12-01",
            "raw_csv": (
                "SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,TOTTRDQTY,TIMESTAMP\n"
                "RELIANCE,EQ,1250.00,1260.00,1245.00,1255.00,10000,2026-12-01\n"
            ),
        },
    ).json()

    # Direct DB insert violating unique
    # (security_id, trading_date, data_source_id, adjustment_policy)
    db_session.add(
        MarketObservation(
            security_id=UUID(ingest["security_id"]),
            data_source_id=UUID(ingest["data_source_id"]),
            retrieval_id=UUID(ingest["retrieval_id"]),
            normalized_record_id=UUID(ingest["normalized_record_id"]),
            trading_date=date(2026, 12, 1),
            open=Decimal("1250.0000"),
            high=Decimal("1260.0000"),
            low=Decimal("1245.0000"),
            close=Decimal("1255.0000"),
            volume=10000,
            retrieved_at=datetime.now(UTC),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_query_ohlcv_filters_by_adjustment_policy_and_data_source(
    client: TestClient,
    db_session: Session,
) -> None:
    security_id, source1_id = _seed_security_and_source(client)
    source2_id = client.post(
        "/api/v1/provenance/sources",
        json={
            "provider_name": "Secondary EOD Source",
            "source_type": "MARKET_DATA",
            "licensing_status": "restricted",
        },
    ).json()["id"]

    csv1 = (
        "SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,TOTTRDQTY,TIMESTAMP\n"
        "RELIANCE,EQ,1250.00,1260.00,1245.00,1255.00,10000,2026-12-01\n"
    )
    csv2 = (
        "SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,TOTTRDQTY,TIMESTAMP\n"
        "RELIANCE,EQ,1251.00,1261.00,1246.00,1256.00,10005,2026-12-01\n"
    )
    ing1 = client.post(
        "/api/v1/market-data/ingest",
        json={
            "security_id": security_id,
            "data_source_id": source1_id,
            "start_date": "2026-12-01",
            "end_date": "2026-12-01",
            "raw_csv": csv1,
        },
    ).json()
    client.post(
        "/api/v1/market-data/ingest",
        json={
            "security_id": security_id,
            "data_source_id": source2_id,
            "start_date": "2026-12-01",
            "end_date": "2026-12-01",
            "raw_csv": csv2,
        },
    )

    # Insert a split_bonus_adjusted bar for the same date/source
    db_session.add(
        MarketObservation(
            security_id=UUID(security_id),
            data_source_id=UUID(source1_id),
            retrieval_id=UUID(ing1["retrieval_id"]),
            normalized_record_id=UUID(ing1["normalized_record_id"]),
            trading_date=date(2026, 12, 1),
            open=Decimal("625.0000"),
            high=Decimal("630.0000"),
            low=Decimal("622.5000"),
            close=Decimal("627.5000"),
            volume=20000,
            adjustment_policy="split_bonus_adjusted",
            retrieved_at=datetime.now(UTC),
        )
    )
    db_session.commit()

    # Default query returns unadjusted only and counts unique trading dates
    default_q = client.get(
        "/api/v1/market-data/ohlcv",
        params={
            "security_id": security_id,
            "start_date": "2026-12-01",
            "end_date": "2026-12-01",
        },
    ).json()
    assert default_q["adjustment_policy"] == "unadjusted"
    assert default_q["observed_sessions"] == 1
    assert len(default_q["bars"]) == 2
    assert all(b["adjustment_policy"] == "unadjusted" for b in default_q["bars"])

    # Filter by specific data_source_id
    src1_q = client.get(
        "/api/v1/market-data/ohlcv",
        params={
            "security_id": security_id,
            "data_source_id": source1_id,
            "start_date": "2026-12-01",
            "end_date": "2026-12-01",
        },
    ).json()
    assert src1_q["data_source_id"] == source1_id
    assert len(src1_q["bars"]) == 1
    assert Decimal(src1_q["bars"][0]["close"]) == Decimal("1255.0000")

    # Filter by split_bonus_adjusted
    adj_q = client.get(
        "/api/v1/market-data/ohlcv",
        params={
            "security_id": security_id,
            "adjustment_policy": "split_bonus_adjusted",
            "start_date": "2026-12-01",
            "end_date": "2026-12-01",
        },
    ).json()
    assert adj_q["adjustment_policy"] == "split_bonus_adjusted"
    assert len(adj_q["bars"]) == 1
    assert Decimal(adj_q["bars"][0]["close"]) == Decimal("627.5000")


def test_atomic_rollback_when_observation_commit_fails(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    security_id, source_id = _seed_security_and_source(client)

    def _fail_commit() -> None:
        raise IntegrityError("simulated constraint failure", params=None, orig=Exception("boom"))

    monkeypatch.setattr(db_session, "commit", _fail_commit)

    resp = client.post(
        "/api/v1/market-data/ingest",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "start_date": "2026-12-01",
            "end_date": "2026-12-01",
            "raw_csv": (
                "SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,TOTTRDQTY,TIMESTAMP\n"
                "RELIANCE,EQ,1250.00,1260.00,1245.00,1255.00,10000,2026-12-01\n"
            ),
        },
    )
    assert resp.status_code == 409

    # No misleading 'succeeded' retrieval, raw payload, normalized record, or bar left behind
    assert db_session.query(SourceRetrieval).count() == 0
    assert db_session.query(RawPayload).count() == 0
    assert db_session.query(NormalizedRecord).count() == 0
    assert db_session.query(MarketObservation).count() == 0


def test_ingestion_status_excludes_non_market_data_sources(client: TestClient) -> None:
    security_id, market_source_id = _seed_security_and_source(client)
    filing_source_id = client.post(
        "/api/v1/provenance/sources",
        json={
            "provider_name": "BSE Corporate Filings",
            "source_type": "EXCHANGE_FILING",
            "licensing_status": "restricted",
        },
    ).json()["id"]

    # Record a non-market-data retrieval for the same security
    client.post(
        "/api/v1/provenance/retrievals",
        json={
            "data_source_id": filing_source_id,
            "security_id": security_id,
            "retrieval_status": "succeeded",
            "raw_payload": {"content_type": "text/plain", "raw_content": "filing"},
        },
    )
    # Record a market-data ingestion
    client.post(
        "/api/v1/market-data/ingest",
        json={
            "security_id": security_id,
            "data_source_id": market_source_id,
            "start_date": "2026-12-01",
            "end_date": "2026-12-01",
            "raw_csv": (
                "SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,TOTTRDQTY,TIMESTAMP\n"
                "RELIANCE,EQ,1250.00,1260.00,1245.00,1255.00,10000,2026-12-01\n"
            ),
        },
    )

    status_items = client.get(
        "/api/v1/market-data/ingestion-status",
        params={"security_id": security_id},
    ).json()
    assert len(status_items) == 1
    assert status_items[0]["data_source_id"] == market_source_id
