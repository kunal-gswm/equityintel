"""Deterministic tests for financial data quality validation and summaries."""

from collections.abc import Generator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import Base, create_db_engine, create_session_factory, get_db
from app.financials.models import FinancialLineItem
from app.main import create_app
from app.provenance.models import SourceRetrieval


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_quality.db"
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


def _seed_company_and_source(
    client: TestClient,
    licensing_status: str = "permitted",
    freshness_hours: int = 24,
) -> tuple[str, str, str, str]:
    company_id = client.post(
        "/api/v1/securities/companies",
        json={
            "legal_name": "Quality Test Corp Ltd",
            "common_name": "Quality Test",
            "allow_duplicate_name": True,
        },
    ).json()["id"]
    source_id = client.post(
        "/api/v1/provenance/sources",
        json={
            "provider_name": f"Filing Source {company_id[:8]}",
            "source_type": "EXCHANGE_FILING",
            "licensing_status": licensing_status,
            "expected_freshness_hours": freshness_hours,
        },
    ).json()["id"]
    ret = client.post(
        "/api/v1/provenance/retrievals",
        json={
            "data_source_id": source_id,
            "retrieval_status": "succeeded",
            "raw_payload": {"content_type": "application/json", "raw_content": "{}"},
        },
    ).json()
    norm = client.post(
        "/api/v1/provenance/records",
        json={
            "data_source_id": source_id,
            "retrieval_id": ret["id"],
            "raw_payload_id": ret["raw_payload_id"],
            "record_domain": "financial_statement",
            "transformation_id": "xbrl.v1",
            "normalization_status": "normalized",
            "normalized_data_json": {"ok": True},
        },
    ).json()
    return company_id, source_id, ret["id"], norm["id"]


def test_reconciliations_income_balance_cashflow_and_reproducibility(
    client: TestClient,
    db_session: Session,
) -> None:
    company_id, source_id, ret_id, norm_id = _seed_company_and_source(client)

    # Historical period (2022) retrieved recently -> should NOT be marked stale
    period_id = client.post(
        "/api/v1/financials/periods",
        json={
            "company_id": company_id,
            "period_start": "2021-04-01",
            "period_end": "2022-03-31",
            "fiscal_year": "FY2022",
            "reporting_frequency": "annual",
            "reporting_basis": "consolidated",
            "published_at": "2022-05-20T10:00:00Z",
            "currency": "INR",
            "data_source_id": source_id,
            "retrieval_id": ret_id,
            "normalized_record_id": norm_id,
        },
    ).json()["id"]

    items = [
        {
            "statement_type": "income_statement",
            "metric_key": "revenue_from_operations",
            "original_label": "Revenue",
            "reported_value": "1000.0000",
            "unit": "crores",
        },
        {
            "statement_type": "income_statement",
            "metric_key": "other_income",
            "original_label": "Other income",
            "reported_value": "50.0000",
            "unit": "crores",
        },
        {
            "statement_type": "income_statement",
            "metric_key": "total_income",
            "original_label": "Total income",
            "reported_value": "1050.0000",
            "unit": "crores",
        },
        {
            "statement_type": "income_statement",
            "metric_key": "total_expenses",
            "original_label": "Total expenses",
            "reported_value": "800.0000",
            "unit": "crores",
        },
        {
            "statement_type": "income_statement",
            "metric_key": "profit_before_tax",
            "original_label": "PBT",
            "reported_value": "250.0000",
            "unit": "crores",
        },
        {
            "statement_type": "balance_sheet",
            "metric_key": "total_assets",
            "original_label": "Total assets",
            "reported_value": "5000.0000",
            "unit": "crores",
        },
        {
            "statement_type": "balance_sheet",
            "metric_key": "total_equity_and_liabilities",
            "original_label": "Total equity & liabilities",
            "reported_value": "5000.5000",
            "unit": "crores",
        },
        {
            "statement_type": "cash_flow",
            "metric_key": "operating_cash_flow",
            "original_label": "CFO",
            "reported_value": "300.0000",
            "unit": "crores",
        },
        {
            "statement_type": "cash_flow",
            "metric_key": "investing_cash_flow",
            "original_label": "CFI",
            "reported_value": "-120.0000",
            "unit": "crores",
        },
        {
            "statement_type": "cash_flow",
            "metric_key": "financing_cash_flow",
            "original_label": "CFF",
            "reported_value": "-80.0000",
            "unit": "crores",
        },
        {
            "statement_type": "cash_flow",
            "metric_key": "fx_effect_on_cash",
            "original_label": "FX effect",
            "reported_value": "5.0000",
            "unit": "crores",
        },
        {
            "statement_type": "cash_flow",
            "metric_key": "net_change_in_cash",
            "original_label": "Net change in cash",
            "reported_value": "105.0000",
            "unit": "crores",
        },
    ]
    client.post(f"/api/v1/financials/periods/{period_id}/line-items", json={"items": items})

    run1 = client.post(f"/api/v1/quality/financial-periods/{period_id}/validate")
    assert run1.status_code == 200
    by_rule = {r["rule_id"]: r for r in run1.json()}

    assert by_rule["STR_PERIOD_DURATION"]["status"] == "passed"
    assert by_rule["FIN_IS_TOTAL_INCOME"]["status"] == "passed"
    assert by_rule["FIN_IS_PROFIT_BEFORE_TAX"]["status"] == "passed"
    assert by_rule["FIN_BS_ACCOUNTING_IDENTITY"]["status"] == "passed"
    assert by_rule["FIN_CF_NET_CHANGE"]["status"] == "passed"
    assert by_rule["PRV_RETRIEVAL_STATUS"]["status"] == "passed"
    assert by_rule["PRV_RETRIEVAL_STATUS"]["observed_json"]["is_stale"] is False

    # Re-running validation is reproducible without duplicating rows
    run2 = client.post(f"/api/v1/quality/financial-periods/{period_id}/validate")
    assert len(run2.json()) == len(run1.json())
    fetched = client.get(f"/api/v1/quality/financial-periods/{period_id}/results").json()
    assert len(fetched) == len(run1.json())

    # Original reported values remain unchanged
    rev_row = (
        db_session.query(FinancialLineItem)
        .filter(
            FinancialLineItem.financial_period_id == UUID(period_id),
            FinancialLineItem.metric_key == "revenue_from_operations",
        )
        .one()
    )
    assert rev_row.reported_value == Decimal("1000.0000")


def test_tolerance_failures_missing_components_and_provenance_flags(
    client: TestClient,
    db_session: Session,
) -> None:
    company_id, source_id, ret_id, norm_id = _seed_company_and_source(
        client, licensing_status="unknown"
    )

    # Unusual duration (40 days for quarterly), unknown published_at
    period_id = client.post(
        "/api/v1/financials/periods",
        json={
            "company_id": company_id,
            "period_start": "2026-01-01",
            "period_end": "2026-02-09",
            "fiscal_year": "FY2026",
            "reporting_frequency": "quarterly",
            "reporting_basis": "standalone",
            "published_at": None,
            "currency": "INR",
            "data_source_id": source_id,
            "retrieval_id": ret_id,
            "normalized_record_id": norm_id,
        },
    ).json()["id"]

    # Balance sheet out of balance; cash flow missing components -> insufficient_data
    client.post(
        f"/api/v1/financials/periods/{period_id}/line-items",
        json={
            "items": [
                {
                    "statement_type": "balance_sheet",
                    "metric_key": "total_assets",
                    "original_label": "Total assets",
                    "reported_value": "5000.0000",
                    "unit": "crores",
                },
                {
                    "statement_type": "balance_sheet",
                    "metric_key": "total_equity_and_liabilities",
                    "original_label": "Total equity & liabilities",
                    "reported_value": "4800.0000",
                    "unit": "crores",
                },
                {
                    "statement_type": "cash_flow",
                    "metric_key": "operating_cash_flow",
                    "original_label": "CFO",
                    "reported_value": "200.0000",
                    "unit": "crores",
                },
            ]
        },
    )

    # Simulate underlying retrieval failing after ingestion
    ret_row = db_session.get(SourceRetrieval, UUID(ret_id))
    assert ret_row is not None
    ret_row.retrieval_status = "failed"
    ret_row.error_detail = "checksum mismatch on audit"
    db_session.commit()

    results = client.post(f"/api/v1/quality/financial-periods/{period_id}/validate").json()
    by_rule = {r["rule_id"]: r for r in results}

    assert by_rule["STR_PERIOD_DURATION"]["status"] == "failed"
    assert by_rule["STR_PERIOD_DURATION"]["severity"] == "warning"
    assert by_rule["FIN_BS_ACCOUNTING_IDENTITY"]["status"] == "failed"
    assert by_rule["FIN_BS_ACCOUNTING_IDENTITY"]["severity"] == "error"
    assert by_rule["FIN_CF_NET_CHANGE"]["status"] == "insufficient_data"
    assert by_rule["FIN_IS_TOTAL_INCOME"]["status"] == "insufficient_data"
    assert by_rule["PRV_LICENSING_STATUS"]["severity"] == "warning"
    assert by_rule["PRV_PUBLICATION_DATE"]["status"] == "insufficient_data"
    assert by_rule["PRV_RETRIEVAL_STATUS"]["status"] == "failed"
    assert by_rule["PRV_RETRIEVAL_STATUS"]["severity"] == "error"


def test_cross_period_isolation_large_changes_and_unit_mismatch(client: TestClient) -> None:
    company_id, source_id, ret_id, norm_id = _seed_company_and_source(client)

    # Period 1 (FY2025 consolidated, crores)
    p1 = client.post(
        "/api/v1/financials/periods",
        json={
            "company_id": company_id,
            "period_start": "2024-04-01",
            "period_end": "2025-03-31",
            "fiscal_year": "FY2025",
            "reporting_frequency": "annual",
            "reporting_basis": "consolidated",
            "published_at": datetime(2025, 5, 15, tzinfo=UTC).isoformat(),
            "currency": "INR",
            "data_source_id": source_id,
            "retrieval_id": ret_id,
            "normalized_record_id": norm_id,
        },
    ).json()["id"]
    client.post(
        f"/api/v1/financials/periods/{p1}/line-items",
        json={
            "items": [
                {
                    "statement_type": "income_statement",
                    "metric_key": "revenue_from_operations",
                    "original_label": "Revenue",
                    "reported_value": "100.0000",
                    "unit": "crores",
                },
                {
                    "statement_type": "income_statement",
                    "metric_key": "other_income",
                    "original_label": "Other income",
                    "reported_value": "10.0000",
                    "unit": "crores",
                },
            ]
        },
    )

    # Period 2 (FY2026 consolidated: revenue +300% -> warning; other_income in lakhs -> skipped)
    p2 = client.post(
        "/api/v1/financials/periods",
        json={
            "company_id": company_id,
            "period_start": "2025-04-01",
            "period_end": "2026-03-31",
            "fiscal_year": "FY2026",
            "reporting_frequency": "annual",
            "reporting_basis": "consolidated",
            "published_at": datetime(2026, 5, 15, tzinfo=UTC).isoformat(),
            "currency": "INR",
            "data_source_id": source_id,
            "retrieval_id": ret_id,
            "normalized_record_id": norm_id,
        },
    ).json()["id"]
    client.post(
        f"/api/v1/financials/periods/{p2}/line-items",
        json={
            "items": [
                {
                    "statement_type": "income_statement",
                    "metric_key": "revenue_from_operations",
                    "original_label": "Revenue",
                    "reported_value": "400.0000",
                    "unit": "crores",
                },
                {
                    "statement_type": "income_statement",
                    "metric_key": "other_income",
                    "original_label": "Other income",
                    "reported_value": "1000.0000",
                    "unit": "lakhs",
                },
            ]
        },
    )

    # Standalone period for FY2026 must NEVER be mixed with consolidated FY2025
    p_stand = client.post(
        "/api/v1/financials/periods",
        json={
            "company_id": company_id,
            "period_start": "2025-04-01",
            "period_end": "2026-03-31",
            "fiscal_year": "FY2026",
            "reporting_frequency": "annual",
            "reporting_basis": "standalone",
            "published_at": datetime(2026, 5, 15, tzinfo=UTC).isoformat(),
            "currency": "INR",
            "data_source_id": source_id,
            "retrieval_id": ret_id,
            "normalized_record_id": norm_id,
        },
    ).json()["id"]
    client.post(
        f"/api/v1/financials/periods/{p_stand}/line-items",
        json={
            "items": [
                {
                    "statement_type": "income_statement",
                    "metric_key": "revenue_from_operations",
                    "original_label": "Revenue",
                    "reported_value": "50.0000",
                    "unit": "crores",
                }
            ]
        },
    )

    summary = client.post(f"/api/v1/quality/companies/{company_id}/validate").json()
    assert summary["total_checks"] > 0
    assert summary["failed_count"] >= 1
    assert summary["warning_count"] >= 1

    xpr_results = [r for r in summary["results"] if r["rule_id"] == "XPR_LARGE_CHANGE"]
    assert len(xpr_results) == 2
    rev_warn = next(
        r for r in xpr_results if r["observed_json"]["metric_key"] == "revenue_from_operations"
    )
    assert rev_warn["severity"] == "warning"
    assert rev_warn["status"] == "failed"
    assert rev_warn["observed_json"]["basis"] == "consolidated"

    unit_skip = next(r for r in xpr_results if r["observed_json"]["metric_key"] == "other_income")
    assert unit_skip["status"] == "insufficient_data"

    # Paginated summary retrieval
    page = client.get(
        f"/api/v1/quality/companies/{company_id}/summary",
        params={"limit": 5, "offset": 0},
    ).json()
    assert page["total_checks"] == summary["total_checks"]
    assert len(page["results"]) == 5
