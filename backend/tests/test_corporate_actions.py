"""Deterministic tests for corporate actions and backward-adjusted OHLCV series."""

from collections.abc import Generator
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.corporate_actions.models import MarketObservationAdjustment
from app.db import Base, create_db_engine, create_session_factory, get_db
from app.main import create_app
from app.market_data.models import MarketObservation
from app.provenance.models import SourceRetrieval


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_corp_actions.db"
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


def _seed_security_source_and_bars(
    client: TestClient,
    csv_rows: str,
    start_date: str,
    end_date: str,
) -> tuple[str, str]:
    company_id = client.post(
        "/api/v1/securities/companies",
        json={"legal_name": "Test Motors Limited", "common_name": "Test Motors"},
    ).json()["id"]
    security_id = client.post(
        "/api/v1/securities",
        json={
            "company_id": company_id,
            "isin": "INE155A01022",
            "exchange": "NSE",
            "symbol": "TESTMOTORS",
            "series": "EQ",
        },
    ).json()["id"]
    source_id = client.post(
        "/api/v1/provenance/sources",
        json={
            "provider_name": "NSE Official EOD Bhavcopy",
            "source_type": "MARKET_DATA",
            "licensing_status": "restricted",
        },
    ).json()["id"]
    ingest = client.post(
        "/api/v1/market-data/ingest",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "start_date": start_date,
            "end_date": end_date,
            "raw_csv": (
                "SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,TOTTRDQTY,TIMESTAMP\n" + csv_rows
            ),
        },
    )
    assert ingest.status_code == 201
    return security_id, source_id


def test_split_adjustment_ex_date_boundary_and_isolation(
    client: TestClient,
    db_session: Session,
) -> None:
    # 5:1 split on 2026-12-03: pre-ex-date price * 0.2, volume * 5
    csv_rows = (
        "TESTMOTORS,EQ,1000.00,1050.00,980.00,1000.00,10000,2026-12-01\n"
        "TESTMOTORS,EQ,1010.00,1025.00,995.00,1000.00,12000,2026-12-02\n"
        "TESTMOTORS,EQ,200.00,205.00,195.00,202.00,52000,2026-12-03\n"
    )
    security_id, source_id = _seed_security_source_and_bars(
        client, csv_rows, "2026-12-01", "2026-12-03"
    )

    ca_resp = client.post(
        "/api/v1/corporate-actions",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "action_type": "SPLIT",
            "announcement_date": "2026-11-15",
            "ex_date": "2026-12-03",
            "record_date": "2026-12-03",
            "ratio_numerator": "5",
            "ratio_denominator": "1",
            "verification_status": "verified",
        },
    )
    assert ca_resp.status_code == 201
    ca_id = UUID(ca_resp.json()["id"])

    adj_resp = client.post(
        "/api/v1/corporate-actions/adjust",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "target_policy": "split_bonus_adjusted",
        },
    )
    assert adj_resp.status_code == 200
    assert adj_resp.json()["adjusted_bars"] == 3

    # Original unadjusted bars remain untouched
    raw_q = client.get(
        "/api/v1/market-data/ohlcv",
        params={"security_id": security_id, "start_date": "2026-12-01", "end_date": "2026-12-03"},
    ).json()
    assert raw_q["adjustment_policy"] == "unadjusted"
    assert Decimal(raw_q["bars"][0]["close"]) == Decimal("1000.0000")
    assert raw_q["bars"][0]["volume"] == 10000

    # Adjusted bars match hand-calculated 0.2x price and 5x volume pre-ex-date, 1x on ex-date
    adj_q = client.get(
        "/api/v1/market-data/ohlcv",
        params={
            "security_id": security_id,
            "start_date": "2026-12-01",
            "end_date": "2026-12-03",
            "adjustment_policy": "split_bonus_adjusted",
        },
    ).json()
    assert adj_q["adjustment_policy"] == "split_bonus_adjusted"
    b0, b1, b2 = adj_q["bars"]
    assert Decimal(b0["open"]) == Decimal("200.0000")
    assert Decimal(b0["high"]) == Decimal("210.0000")
    assert Decimal(b0["low"]) == Decimal("196.0000")
    assert Decimal(b0["close"]) == Decimal("200.0000")
    assert b0["volume"] == 50000

    assert Decimal(b1["close"]) == Decimal("200.0000")
    assert b1["volume"] == 60000

    # Ex-date bar is unchanged
    assert Decimal(b2["close"]) == Decimal("202.0000")
    assert b2["volume"] == 52000

    # Traceability links exist in market_observation_adjustments
    links = db_session.query(MarketObservationAdjustment).all()
    assert len(links) == 3
    assert any(link.corporate_action_id == ca_id for link in links)

    # Repeated adjustment run is idempotent
    repeat = client.post(
        "/api/v1/corporate-actions/adjust",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "target_policy": "split_bonus_adjusted",
        },
    ).json()
    assert repeat["adjusted_bars"] == 0
    assert repeat["unchanged_bars"] == 3


def test_bonus_and_dividend_multiple_actions_hand_calculated(client: TestClient) -> None:
    # 2026-12-02: raw close 1000, vol 10000
    # 2026-12-03: 1:1 BONUS (price_factor = 0.5, vol_factor = 2)
    # 2026-12-04: raw close 500, vol 20000
    # 2026-12-05: DIVIDEND 25.00 (prior close 500 -> price_factor = 475/500 = 0.95)
    # 2026-12-05: raw close 475, vol 18000
    csv_rows = (
        "TESTMOTORS,EQ,1000.00,1000.00,1000.00,1000.00,10000,2026-12-02\n"
        "TESTMOTORS,EQ,500.00,500.00,500.00,500.00,20000,2026-12-04\n"
        "TESTMOTORS,EQ,475.00,475.00,475.00,475.00,18000,2026-12-05\n"
    )
    security_id, source_id = _seed_security_source_and_bars(
        client, csv_rows, "2026-12-02", "2026-12-05"
    )

    client.post(
        "/api/v1/corporate-actions",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "action_type": "BONUS",
            "ex_date": "2026-12-03",
            "ratio_numerator": "1",
            "ratio_denominator": "1",
            "verification_status": "verified",
        },
    )
    client.post(
        "/api/v1/corporate-actions",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "action_type": "DIVIDEND",
            "ex_date": "2026-12-05",
            "cash_amount": "25.00",
            "verification_status": "verified",
        },
    )

    # split_bonus_adjusted ignores dividend: 2026-12-02 -> 500.0000, vol 20000
    client.post(
        "/api/v1/corporate-actions/adjust",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "target_policy": "split_bonus_adjusted",
        },
    )
    sb_q = client.get(
        "/api/v1/market-data/ohlcv",
        params={
            "security_id": security_id,
            "start_date": "2026-12-02",
            "end_date": "2026-12-05",
            "adjustment_policy": "split_bonus_adjusted",
        },
    ).json()
    assert Decimal(sb_q["bars"][0]["close"]) == Decimal("500.0000")
    assert sb_q["bars"][0]["volume"] == 20000

    # total_return_adjusted applies bonus * dividend:
    # 2026-12-02: 1000 * 0.5 * 0.95 = 475.0000, vol = 20000
    # 2026-12-04: 500 * 0.95 = 475.0000, vol = 20000
    # 2026-12-05: 475.0000, vol = 18000
    client.post(
        "/api/v1/corporate-actions/adjust",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "target_policy": "total_return_adjusted",
        },
    )
    tr_q = client.get(
        "/api/v1/market-data/ohlcv",
        params={
            "security_id": security_id,
            "start_date": "2026-12-02",
            "end_date": "2026-12-05",
            "adjustment_policy": "total_return_adjusted",
        },
    ).json()
    assert [Decimal(b["close"]) for b in tr_q["bars"]] == [
        Decimal("475.0000"),
        Decimal("475.0000"),
        Decimal("475.0000"),
    ]
    assert [b["volume"] for b in tr_q["bars"]] == [20000, 20000, 18000]


def test_incomplete_duplicate_and_unverified_corporate_actions(client: TestClient) -> None:
    csv_rows = "TESTMOTORS,EQ,100.00,105.00,98.00,100.00,1000,2026-12-01\n"
    security_id, source_id = _seed_security_source_and_bars(
        client, csv_rows, "2026-12-01", "2026-12-01"
    )

    # Incomplete SPLIT rejected
    bad_split = client.post(
        "/api/v1/corporate-actions",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "action_type": "SPLIT",
            "ex_date": "2026-12-02",
        },
    )
    assert bad_split.status_code == 422

    # Unverified SPLIT is stored, flagged, and NOT applied
    unverified = client.post(
        "/api/v1/corporate-actions",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "action_type": "SPLIT",
            "ex_date": "2026-12-02",
            "ratio_numerator": "2",
            "ratio_denominator": "1",
            "verification_status": "unverified",
        },
    )
    assert unverified.status_code == 201

    # Duplicate (security_id, ex_date, action_type) rejected
    dup = client.post(
        "/api/v1/corporate-actions",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "action_type": "SPLIT",
            "ex_date": "2026-12-02",
            "ratio_numerator": "2",
            "ratio_denominator": "1",
        },
    )
    assert dup.status_code == 409

    # List corporate actions endpoint
    listed = client.get("/api/v1/corporate-actions", params={"security_id": security_id}).json()
    assert len(listed) == 1
    assert listed[0]["verification_status"] == "unverified"

    adj = client.post(
        "/api/v1/corporate-actions/adjust",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "target_policy": "split_bonus_adjusted",
        },
    ).json()
    assert adj["applied_action_ids"] == []
    assert any("unverified SPLIT" in w for w in adj["warnings"])


def test_adjustment_rollback_on_persistence_failure(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csv_rows = "TESTMOTORS,EQ,100.00,105.00,98.00,100.00,1000,2026-12-01\n"
    security_id, source_id = _seed_security_source_and_bars(
        client, csv_rows, "2026-12-01", "2026-12-01"
    )
    client.post(
        "/api/v1/corporate-actions",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "action_type": "SPLIT",
            "ex_date": "2026-12-02",
            "ratio_numerator": "2",
            "ratio_denominator": "1",
            "verification_status": "verified",
        },
    )

    retrievals_before = db_session.query(SourceRetrieval).count()

    def _fail_commit() -> None:
        raise IntegrityError("simulated failure", params=None, orig=Exception("boom"))

    monkeypatch.setattr(db_session, "commit", _fail_commit)

    resp = client.post(
        "/api/v1/corporate-actions/adjust",
        json={
            "security_id": security_id,
            "data_source_id": source_id,
            "target_policy": "split_bonus_adjusted",
        },
    )
    assert resp.status_code == 409
    assert db_session.query(SourceRetrieval).count() == retrievals_before
    assert (
        db_session.query(MarketObservation)
        .filter(MarketObservation.adjustment_policy == "split_bonus_adjusted")
        .count()
        == 0
    )
