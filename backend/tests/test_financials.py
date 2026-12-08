"""Deterministic tests for financial reporting periods, line items, and provenance."""

from collections.abc import Generator
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import Base, create_db_engine, create_session_factory, get_db
from app.financials.models import FinancialLineItem, FinancialPeriod
from app.main import create_app
from app.securities.models import Company


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_financials.db"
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


def _seed_company_and_provenance(
    client: TestClient,
    licensing_status: str = "permitted",
    retrieval_status: str = "succeeded",
) -> tuple[str, str, str, str]:
    company_id = client.post(
        "/api/v1/securities/companies",
        json={
            "legal_name": "Sample Engineering Limited",
            "common_name": "Sample Engg",
            "allow_duplicate_name": True,
        },
    ).json()["id"]
    source_id = client.post(
        "/api/v1/provenance/sources",
        json={
            "provider_name": f"Exchange XBRL Filing {company_id[:8]}",
            "source_type": "EXCHANGE_FILING",
            "licensing_status": licensing_status,
        },
    ).json()["id"]
    ret_payload: dict[str, object] = {
        "data_source_id": source_id,
        "retrieval_status": retrieval_status,
        "raw_payload": {"content_type": "application/json", "raw_content": '{"filing":"ok"}'},
    }
    if retrieval_status == "failed":
        ret_payload["error_detail"] = "HTTP 500"

    ret = client.post("/api/v1/provenance/retrievals", json=ret_payload).json()
    norm_status = "failed" if retrieval_status == "failed" else "normalized"
    norm = client.post(
        "/api/v1/provenance/records",
        json={
            "data_source_id": source_id,
            "retrieval_id": ret["id"],
            "raw_payload_id": ret["raw_payload_id"],
            "record_domain": "financial_statement",
            "transformation_id": "xbrl_parse.v1",
            "normalization_status": norm_status,
            "normalized_data_json": {"status": "ok"},
        },
    ).json()
    return company_id, source_id, ret["id"], norm["id"]


def test_frequencies_bases_statements_decimal_and_missing_values(client: TestClient) -> None:
    company_id, source_id, ret_id, norm_id = _seed_company_and_provenance(client)

    # Create quarterly, half_yearly, and annual periods; plus standalone vs consolidated
    q1 = client.post(
        "/api/v1/financials/periods",
        json={
            "company_id": company_id,
            "period_start": "2025-04-01",
            "period_end": "2025-06-30",
            "fiscal_year": "FY2026",
            "reporting_frequency": "quarterly",
            "reporting_basis": "consolidated",
            "published_at": None,
            "currency": "INR",
            "filing_reference": "NSE/XBRL/Q1FY26",
            "data_source_id": source_id,
            "retrieval_id": ret_id,
            "normalized_record_id": norm_id,
        },
    )
    assert q1.status_code == 201
    assert q1.json()["has_unknown_publication_time"] is True
    q1_id = q1.json()["id"]

    # Standalone for the exact same period_end and frequency succeeds
    q1_standalone = client.post(
        "/api/v1/financials/periods",
        json={
            "company_id": company_id,
            "period_start": "2025-04-01",
            "period_end": "2025-06-30",
            "fiscal_year": "FY2026",
            "reporting_frequency": "quarterly",
            "reporting_basis": "standalone",
            "published_at": "2025-07-25T12:00:00Z",
            "currency": "INR",
            "data_source_id": source_id,
            "retrieval_id": ret_id,
            "normalized_record_id": norm_id,
        },
    )
    assert q1_standalone.status_code == 201
    assert q1_standalone.json()["has_unknown_publication_time"] is False

    h1 = client.post(
        "/api/v1/financials/periods",
        json={
            "company_id": company_id,
            "period_start": "2025-04-01",
            "period_end": "2025-09-30",
            "fiscal_year": "FY2026",
            "reporting_frequency": "half_yearly",
            "reporting_basis": "consolidated",
            "data_source_id": source_id,
            "retrieval_id": ret_id,
            "normalized_record_id": norm_id,
        },
    )
    assert h1.status_code == 201

    fy = client.post(
        "/api/v1/financials/periods",
        json={
            "company_id": company_id,
            "period_start": "2025-04-01",
            "period_end": "2026-03-31",
            "fiscal_year": "FY2026",
            "reporting_frequency": "annual",
            "reporting_basis": "consolidated",
            "data_source_id": source_id,
            "retrieval_id": ret_id,
            "normalized_record_id": norm_id,
        },
    )
    assert fy.status_code == 201

    listed = client.get("/api/v1/financials/periods", params={"company_id": company_id})
    assert listed.status_code == 200
    assert len(listed.json()) == 4

    # Add income_statement, balance_sheet, cash_flow items including NULL missing value
    items_resp = client.post(
        f"/api/v1/financials/periods/{q1_id}/line-items",
        json={
            "items": [
                {
                    "statement_type": "income_statement",
                    "metric_key": "revenue_from_operations",
                    "original_label": "Revenue from operations",
                    "reported_value": "123456.7891",
                    "unit": "crores",
                    "original_value_text": "1,23,456.7891",
                    "original_unit": "Rs. in Crores",
                },
                {
                    "statement_type": "income_statement",
                    "metric_key": "other_income",
                    "original_label": "Other income",
                    "reported_value": None,
                    "unit": "crores",
                    "notes": "Not disclosed separately in abridged filing",
                },
                {
                    "statement_type": "balance_sheet",
                    "metric_key": "total_equity",
                    "original_label": "Total equity",
                    "reported_value": "45000.2500",
                    "unit": "crores",
                },
                {
                    "statement_type": "cash_flow",
                    "metric_key": "cash_from_operations",
                    "original_label": "Net cash from operating activities",
                    "reported_value": "15200.1000",
                    "unit": "crores",
                },
            ]
        },
    )
    assert items_resp.status_code == 201

    detail = client.get(f"/api/v1/financials/periods/{q1_id}").json()
    assert len(detail["line_items"]) == 4
    by_key = {i["metric_key"]: i for i in detail["line_items"]}
    assert Decimal(by_key["revenue_from_operations"]["reported_value"]) == Decimal("123456.7891")
    assert by_key["revenue_from_operations"]["original_unit"] == "Rs. in Crores"
    assert by_key["other_income"]["reported_value"] is None  # Missing stays None, never 0

    # Query line items by date range, statement_type, and reporting_basis
    q_inc = client.get(
        "/api/v1/financials/line-items",
        params={
            "company_id": company_id,
            "start_date": "2025-06-01",
            "end_date": "2025-07-01",
            "statement_type": "income_statement",
            "reporting_basis": "consolidated",
        },
    ).json()
    assert len(q_inc) == 2
    assert all(entry["reporting_basis"] == "consolidated" for entry in q_inc)


def test_duplicate_period_duplicate_metric_and_validation_errors(client: TestClient) -> None:
    company_id, source_id, ret_id, norm_id = _seed_company_and_provenance(client)

    base_period = {
        "company_id": company_id,
        "period_start": "2025-04-01",
        "period_end": "2026-03-31",
        "fiscal_year": "FY2026",
        "reporting_frequency": "annual",
        "reporting_basis": "consolidated",
        "currency": "INR",
        "data_source_id": source_id,
        "retrieval_id": ret_id,
        "normalized_record_id": norm_id,
    }
    first = client.post("/api/v1/financials/periods", json=base_period)
    assert first.status_code == 201
    period_id = first.json()["id"]

    # Duplicate period rejected
    dup_period = client.post("/api/v1/financials/periods", json=base_period)
    assert dup_period.status_code == 409

    # Invalid period dates rejected
    bad_dates = client.post(
        "/api/v1/financials/periods",
        json={
            **base_period,
            "reporting_basis": "standalone",
            "period_start": "2026-04-01",
            "period_end": "2026-03-31",
        },
    )
    assert bad_dates.status_code == 422

    # Invalid currency rejected
    bad_curr = client.post(
        "/api/v1/financials/periods",
        json={**base_period, "reporting_basis": "standalone", "currency": "IN1"},
    )
    assert bad_curr.status_code == 422

    # Invalid unit rejected
    bad_unit = client.post(
        f"/api/v1/financials/periods/{period_id}/line-items",
        json={
            "items": [
                {
                    "statement_type": "income_statement",
                    "metric_key": "revenue",
                    "original_label": "Revenue",
                    "reported_value": "100",
                    "unit": "billions",
                }
            ]
        },
    )
    assert bad_unit.status_code == 422

    # Duplicate metric within same period & statement_type rejected
    ok_item = {
        "statement_type": "income_statement",
        "metric_key": "revenue_from_operations",
        "original_label": "Revenue",
        "reported_value": "100.0000",
        "unit": "crores",
    }
    assert (
        client.post(
            f"/api/v1/financials/periods/{period_id}/line-items", json={"items": [ok_item]}
        ).status_code
        == 201
    )
    dup_metric = client.post(
        f"/api/v1/financials/periods/{period_id}/line-items", json={"items": [ok_item]}
    )
    assert dup_metric.status_code == 409


def test_provenance_consistency_and_db_constraints(
    client: TestClient,
    db_session: Session,
) -> None:
    c1, s1, r1, n1 = _seed_company_and_provenance(client)
    _, s2, r2, n2 = _seed_company_and_provenance(client)

    # Mismatched provenance chain rejected
    mismatch = client.post(
        "/api/v1/financials/periods",
        json={
            "company_id": c1,
            "period_start": "2025-04-01",
            "period_end": "2026-03-31",
            "fiscal_year": "FY2026",
            "reporting_frequency": "annual",
            "reporting_basis": "consolidated",
            "data_source_id": s1,
            "retrieval_id": r2,
            "normalized_record_id": n1,
        },
    )
    assert mismatch.status_code == 422

    # Failed retrieval rejected as provenance
    c_fail, s_fail, r_fail, n_fail = _seed_company_and_provenance(
        client, retrieval_status="failed"
    )
    failed_prov = client.post(
        "/api/v1/financials/periods",
        json={
            "company_id": c_fail,
            "period_start": "2025-04-01",
            "period_end": "2026-03-31",
            "fiscal_year": "FY2026",
            "reporting_frequency": "annual",
            "reporting_basis": "consolidated",
            "data_source_id": s_fail,
            "retrieval_id": r_fail,
            "normalized_record_id": n_fail,
        },
    )
    assert failed_prov.status_code == 422

    # Valid period + line item, then verify ON DELETE RESTRICT on Company
    p = client.post(
        "/api/v1/financials/periods",
        json={
            "company_id": c1,
            "period_start": "2025-04-01",
            "period_end": "2026-03-31",
            "fiscal_year": "FY2026",
            "reporting_frequency": "annual",
            "reporting_basis": "consolidated",
            "data_source_id": s1,
            "retrieval_id": r1,
            "normalized_record_id": n1,
        },
    ).json()
    client.post(
        f"/api/v1/financials/periods/{p['id']}/line-items",
        json={
            "items": [
                {
                    "statement_type": "income_statement",
                    "metric_key": "pat",
                    "original_label": "Profit after tax",
                    "reported_value": "50.0000",
                    "unit": "crores",
                }
            ]
        },
    )
    assert db_session.query(FinancialLineItem).count() == 1

    with pytest.raises(IntegrityError):
        db_session.execute(delete(Company).where(Company.id == UUID(c1)))
        db_session.commit()
    db_session.rollback()

    # Deleting period cascades to line items
    db_session.execute(delete(FinancialPeriod).where(FinancialPeriod.id == UUID(p["id"])))
    db_session.commit()
    assert db_session.query(FinancialLineItem).count() == 0
