"""Tests for source registry, retrieval logging, raw/normalized separation, and provenance."""

import hashlib
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import Base, create_db_engine, create_session_factory, get_db
from app.main import create_app
from app.provenance.models import DataSource, NormalizedRecord, RawPayload, SourceRetrieval


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_provenance.db"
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


def test_source_creation_retrieval_and_default_unknown_licensing(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/provenance/sources",
        json={
            "provider_name": "NSE Equity Master",
            "source_type": "REFERENCE_MASTER",
            "reference_url": "https://www.nseindia.com",
            "expected_freshness_hours": 24,
        },
    )
    assert resp.status_code == 201
    created = resp.json()
    assert created["licensing_status"] == "unknown"
    assert created["is_active"] is True

    fetched = client.get(f"/api/v1/provenance/sources/{created['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["provider_name"] == "NSE Equity Master"

    listed = client.get("/api/v1/provenance/sources")
    assert listed.status_code == 200
    assert len(listed.json()) == 1


def test_prohibited_source_rejects_succeeded_retrieval_but_allows_failed_log(
    client: TestClient,
) -> None:
    source_id = client.post(
        "/api/v1/provenance/sources",
        json={
            "provider_name": "Restricted Scraper",
            "source_type": "MARKET_DATA",
            "licensing_status": "prohibited",
        },
    ).json()["id"]

    blocked = client.post(
        "/api/v1/provenance/retrievals",
        json={
            "data_source_id": source_id,
            "retrieval_status": "succeeded",
            "raw_payload": {"content_type": "application/json", "raw_content": "{}"},
        },
    )
    assert blocked.status_code == 422

    failed_log = client.post(
        "/api/v1/provenance/retrievals",
        json={
            "data_source_id": source_id,
            "retrieval_status": "failed",
            "error_detail": "Blocked by licensing policy: prohibited",
        },
    )
    assert failed_log.status_code == 201
    assert failed_log.json()["freshness_status"] == "failed"


def test_checksum_consistency_and_raw_vs_normalized_separation(client: TestClient) -> None:
    company_id = client.post(
        "/api/v1/securities/companies",
        json={"legal_name": "Infosys Limited", "common_name": "Infosys"},
    ).json()["id"]
    security_id = client.post(
        "/api/v1/securities",
        json={
            "company_id": company_id,
            "isin": "INE009A01021",
            "exchange": "NSE",
            "symbol": "INFY",
            "series": "EQ",
        },
    ).json()["id"]

    source_id = client.post(
        "/api/v1/provenance/sources",
        json={
            "provider_name": "Exchange Filing Feed",
            "source_type": "EXCHANGE_FILING",
            "licensing_status": "permitted",
            "terms_reference": "https://example.com/terms",
            "expected_freshness_hours": 48,
        },
    ).json()["id"]

    raw_text = '{"symbol":"INFY","close":1842.50}'
    expected_sha = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()

    # Mismatched checksum is rejected
    bad_checksum = client.post(
        "/api/v1/provenance/retrievals",
        json={
            "data_source_id": source_id,
            "security_id": security_id,
            "retrieval_status": "succeeded",
            "raw_payload": {
                "content_type": "application/json",
                "raw_content": raw_text,
                "expected_checksum": "0" * 64,
            },
        },
    )
    assert bad_checksum.status_code == 422

    # Valid retrieval with matching checksum and explicit published_at
    published_at = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    retrieval = client.post(
        "/api/v1/provenance/retrievals",
        json={
            "data_source_id": source_id,
            "security_id": security_id,
            "published_at": published_at,
            "retrieval_status": "succeeded",
            "source_reference": "https://example.com/filings/infy",
            "raw_payload": {
                "content_type": "application/json",
                "raw_content": raw_text,
                "expected_checksum": expected_sha,
            },
        },
    )
    assert retrieval.status_code == 201
    ret_data = retrieval.json()
    assert ret_data["payload_checksum"] == expected_sha
    assert ret_data["has_unknown_publication_time"] is False
    assert ret_data["is_stale"] is False
    assert ret_data["freshness_status"] == "fresh"

    # Normalize into separate NormalizedRecord without altering raw payload
    norm_resp = client.post(
        "/api/v1/provenance/records",
        json={
            "data_source_id": source_id,
            "retrieval_id": ret_data["id"],
            "raw_payload_id": ret_data["raw_payload_id"],
            "security_id": security_id,
            "record_domain": "market_price",
            "transformation_id": "price_norm.v1",
            "normalization_status": "normalized",
            "normalized_data_json": {"close_inr": "1842.50", "currency": "INR"},
        },
    )
    assert norm_resp.status_code == 201
    record_id = norm_resp.json()["id"]

    # Full provenance trace links back to raw payload, retrieval, and source
    trace = client.get(f"/api/v1/provenance/records/{record_id}")
    assert trace.status_code == 200
    trace_data = trace.json()
    assert trace_data["data_source"]["id"] == source_id
    assert trace_data["retrieval"]["id"] == ret_data["id"]
    assert trace_data["raw_payload"]["raw_content"] == raw_text
    assert trace_data["raw_payload"]["payload_checksum"] == expected_sha
    assert trace_data["record"]["normalized_data_json"] == {
        "close_inr": "1842.50",
        "currency": "INR",
    }


def test_stale_data_and_unknown_publication_timestamp_visibility(client: TestClient) -> None:
    source_id = client.post(
        "/api/v1/provenance/sources",
        json={
            "provider_name": "Daily Feed",
            "source_type": "MARKET_DATA",
            "licensing_status": "restricted",
            "expected_freshness_hours": 12,
        },
    ).json()["id"]

    old_retrieved = datetime.now(UTC) - timedelta(hours=36)
    ret = client.post(
        "/api/v1/provenance/retrievals",
        json={
            "data_source_id": source_id,
            "retrieved_at": old_retrieved.isoformat(),
            "published_at": None,
            "retrieval_status": "partial",
            "raw_payload": {"content_type": "text/csv", "raw_content": "date,close\n"},
        },
    )
    assert ret.status_code == 201
    data = ret.json()
    assert data["has_unknown_publication_time"] is True
    assert data["is_stale"] is True
    assert data["freshness_status"] == "stale"


def test_invalid_or_missing_provenance_and_failed_retrieval_rules(client: TestClient) -> None:
    s1 = client.post(
        "/api/v1/provenance/sources",
        json={"provider_name": "Source One", "source_type": "OTHER"},
    ).json()["id"]
    s2 = client.post(
        "/api/v1/provenance/sources",
        json={"provider_name": "Source Two", "source_type": "OTHER"},
    ).json()["id"]

    ret1 = client.post(
        "/api/v1/provenance/retrievals",
        json={
            "data_source_id": s1,
            "retrieval_status": "succeeded",
            "raw_payload": {"content_type": "text/plain", "raw_content": "ok"},
        },
    ).json()

    # Mismatched data_source_id vs retrieval_id
    mismatch_source = client.post(
        "/api/v1/provenance/records",
        json={
            "data_source_id": s2,
            "retrieval_id": ret1["id"],
            "raw_payload_id": ret1["raw_payload_id"],
            "record_domain": "other",
            "transformation_id": "t.v1",
            "normalized_data_json": {"k": "v"},
        },
    )
    assert mismatch_source.status_code == 422

    # Missing retrieval_id
    missing_ret = client.post(
        "/api/v1/provenance/records",
        json={
            "data_source_id": s1,
            "retrieval_id": str(uuid4()),
            "raw_payload_id": ret1["raw_payload_id"],
            "record_domain": "other",
            "transformation_id": "t.v1",
            "normalized_data_json": {"k": "v"},
        },
    )
    assert missing_ret.status_code == 404

    # Failed retrieval requires error_detail
    missing_err = client.post(
        "/api/v1/provenance/retrievals",
        json={"data_source_id": s1, "retrieval_status": "failed"},
    )
    assert missing_err.status_code == 422

    # Cannot mark a normalized record as 'normalized' when retrieval failed
    failed_ret = client.post(
        "/api/v1/provenance/retrievals",
        json={
            "data_source_id": s1,
            "retrieval_status": "failed",
            "error_detail": "HTTP 503",
            "raw_payload": {"content_type": "text/plain", "raw_content": "503"},
        },
    ).json()
    invalid_norm = client.post(
        "/api/v1/provenance/records",
        json={
            "data_source_id": s1,
            "retrieval_id": failed_ret["id"],
            "raw_payload_id": failed_ret["raw_payload_id"],
            "record_domain": "other",
            "transformation_id": "t.v1",
            "normalization_status": "normalized",
            "normalized_data_json": {"k": "v"},
        },
    )
    assert invalid_norm.status_code == 422


def test_provenance_database_constraints(db_session: Session) -> None:
    ds = DataSource(
        provider_name="BSE Bhavcopy",
        source_type="MARKET_DATA",
        licensing_status="unknown",
    )
    db_session.add(ds)
    db_session.commit()

    # Duplicate provider_name rejected
    db_session.add(
        DataSource(provider_name="BSE Bhavcopy", source_type="MARKET_DATA")
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Invalid licensing_status rejected by CHECK constraint
    db_session.add(
        DataSource(
            provider_name="Bad License",
            source_type="MARKET_DATA",
            licensing_status="free_forever",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Failed retrieval without error_detail rejected by CHECK constraint
    db_session.add(
        SourceRetrieval(
            data_source_id=ds.id,
            retrieval_status="failed",
            error_detail=None,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    ret = SourceRetrieval(
        data_source_id=ds.id,
        retrieval_status="succeeded",
        payload_checksum="a" * 64,
    )
    db_session.add(ret)
    db_session.flush()

    raw = RawPayload(
        retrieval_id=ret.id,
        content_type="text/csv",
        raw_content="x",
        payload_checksum="a" * 64,
        byte_size=1,
    )
    db_session.add(raw)
    db_session.flush()

    norm = NormalizedRecord(
        data_source_id=ds.id,
        retrieval_id=ret.id,
        raw_payload_id=raw.id,
        record_domain="market_price",
        transformation_id="bhavcopy.v1",
        normalization_status="normalized",
        normalized_data_json={"close": "100"},
    )
    db_session.add(norm)
    db_session.commit()

    # Deleting referenced data_source or raw_payload is restricted
    with pytest.raises(IntegrityError):
        db_session.execute(delete(DataSource).where(DataSource.id == ds.id))
        db_session.commit()
    db_session.rollback()

    with pytest.raises(IntegrityError):
        db_session.execute(delete(RawPayload).where(RawPayload.id == raw.id))
        db_session.commit()
    db_session.rollback()
