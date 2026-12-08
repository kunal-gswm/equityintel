"""Deterministic tests for fundamental financial ratios and T10 quality gating."""

from collections.abc import Generator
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
    db_file = tmp_path / "test_ratios.db"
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


def _seed_company_and_source(client: TestClient) -> tuple[str, str, str, str]:
    company_id = client.post(
        "/api/v1/securities/companies",
        json={
            "legal_name": "Ratio Test Industries Ltd",
            "common_name": "Ratio Test",
            "allow_duplicate_name": True,
        },
    ).json()["id"]
    source_id = client.post(
        "/api/v1/provenance/sources",
        json={
            "provider_name": f"XBRL Source {company_id[:8]}",
            "source_type": "EXCHANGE_FILING",
            "licensing_status": "permitted",
            "expected_freshness_hours": 48,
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


def _add_period_with_items(
    client: TestClient,
    *,
    company_id: str,
    source_id: str,
    ret_id: str,
    norm_id: str,
    start: str,
    end: str,
    fy: str,
    freq: str,
    basis: str,
    published_at: str | None,
    items: list[dict[str, object]],
) -> str:
    pid = client.post(
        "/api/v1/financials/periods",
        json={
            "company_id": company_id,
            "period_start": start,
            "period_end": end,
            "fiscal_year": fy,
            "reporting_frequency": freq,
            "reporting_basis": basis,
            "published_at": published_at,
            "currency": "INR",
            "data_source_id": source_id,
            "retrieval_id": ret_id,
            "normalized_record_id": norm_id,
        },
    ).json()["id"]
    resp = client.post(f"/api/v1/financials/periods/{pid}/line-items", json={"items": items})
    assert resp.status_code == 201
    return pid


def test_all_16_ratios_point_in_time_and_average_balance(
    client: TestClient,
    db_session: Session,
) -> None:
    company_id, source_id, ret_id, norm_id = _seed_company_and_source(client)

    # Prior annual consolidated period (FY2025) for opening balances
    _add_period_with_items(
        client,
        company_id=company_id,
        source_id=source_id,
        ret_id=ret_id,
        norm_id=norm_id,
        start="2024-04-01",
        end="2025-03-31",
        fy="FY2025",
        freq="annual",
        basis="consolidated",
        published_at="2025-05-15T10:00:00Z",
        items=[
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "original_label": "Total Assets",
                "reported_value": "1000.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Total Equity",
                "reported_value": "400.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "current_liabilities",
                "original_label": "Current Liabilities",
                "reported_value": "200.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "inventories",
                "original_label": "Inventories",
                "reported_value": "100.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "trade_receivables",
                "original_label": "Trade Receivables",
                "reported_value": "150.0000",
                "unit": "crores",
            },
        ],
    )

    # Current annual consolidated period (FY2026)
    p2 = _add_period_with_items(
        client,
        company_id=company_id,
        source_id=source_id,
        ret_id=ret_id,
        norm_id=norm_id,
        start="2025-04-01",
        end="2026-03-31",
        fy="FY2026",
        freq="annual",
        basis="consolidated",
        published_at="2026-05-15T10:00:00Z",
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Revenue",
                "reported_value": "1200.0000",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "cost_of_goods_sold",
                "original_label": "COGS",
                "reported_value": "720.0000",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "gross_profit",
                "original_label": "Gross Profit",
                "reported_value": "480.0000",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "ebit",
                "original_label": "EBIT",
                "reported_value": "300.0000",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "finance_costs",
                "original_label": "Finance Costs",
                "reported_value": "30.0000",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "210.0000",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "weighted_average_diluted_shares",
                "original_label": "Diluted Shares",
                "reported_value": "10.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "original_label": "Total Assets",
                "reported_value": "1400.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity_and_liabilities",
                "original_label": "Total Equity & Liabilities",
                "reported_value": "1400.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Total Equity",
                "reported_value": "600.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_debt",
                "original_label": "Total Debt",
                "reported_value": "300.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "current_assets",
                "original_label": "Current Assets",
                "reported_value": "600.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "inventories",
                "original_label": "Inventories",
                "reported_value": "140.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "cash_and_equivalents",
                "original_label": "Cash",
                "reported_value": "120.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "trade_receivables",
                "original_label": "Trade Receivables",
                "reported_value": "250.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "current_liabilities",
                "original_label": "Current Liabilities",
                "reported_value": "300.0000",
                "unit": "crores",
            },
        ],
    )

    resp = client.post(f"/api/v1/ratios/financial-periods/{p2}/calculate")
    assert resp.status_code == 200
    by_id = {r["ratio_id"]: r for r in resp.json()}
    assert len(by_id) == 16
    assert all(r["status"] == "calculated" for r in by_id.values())

    # Hand-calculated checks:
    # Margins & EPS (flow)
    assert Decimal(by_id["gross_profit_margin"]["ratio_value"]) == Decimal("0.400000")
    assert Decimal(by_id["operating_profit_margin"]["ratio_value"]) == Decimal("0.250000")
    assert Decimal(by_id["net_profit_margin"]["ratio_value"]) == Decimal("0.175000")
    assert Decimal(by_id["eps"]["ratio_value"]) == Decimal("21.000000")

    # Average balance ratios: avg assets = (1000+1400)/2 = 1200; avg equity = (400+600)/2 = 500
    # avg cap employed = 1200 - (200+300)/2 = 950
    assert by_id["roa"]["calculation_method"] == "average_balance"
    assert Decimal(by_id["roa"]["ratio_value"]) == Decimal("0.175000")  # 210 / 1200
    assert Decimal(by_id["roe"]["ratio_value"]) == Decimal("0.420000")  # 210 / 500
    assert Decimal(by_id["roce"]["ratio_value"]) == Decimal("0.315789")  # 300 / 950

    # Liquidity & Leverage (point_in_time)
    assert Decimal(by_id["current_ratio"]["ratio_value"]) == Decimal("2.000000")  # 600 / 300
    assert Decimal(by_id["quick_ratio"]["ratio_value"]) == Decimal("1.533333")  # (600-140)/300
    assert Decimal(by_id["cash_ratio"]["ratio_value"]) == Decimal("0.400000")  # 120 / 300
    assert Decimal(by_id["debt_to_equity"]["ratio_value"]) == Decimal("0.500000")  # 300 / 600
    assert Decimal(by_id["debt_ratio"]["ratio_value"]) == Decimal("0.214286")  # 300 / 1400
    assert Decimal(by_id["interest_coverage"]["ratio_value"]) == Decimal("10.000000")  # 300 / 30

    # Efficiency (average_balance): avg inv = 120, avg rec = 200
    assert Decimal(by_id["asset_turnover"]["ratio_value"]) == Decimal("1.000000")  # 1200 / 1200
    assert Decimal(by_id["inventory_turnover"]["ratio_value"]) == Decimal("6.000000")  # 720 / 120
    assert Decimal(by_id["receivables_turnover"]["ratio_value"]) == Decimal("6.000000")

    # Original statement values remain unchanged
    rev_item = (
        db_session.query(FinancialLineItem)
        .filter(
            FinancialLineItem.financial_period_id == UUID(p2),
            FinancialLineItem.metric_key == "revenue_from_operations",
        )
        .one()
    )
    assert rev_item.reported_value == Decimal("1200.0000")

    # Calculate across all company periods, then query history by ratio_id and reporting_basis
    comp_calc = client.post(f"/api/v1/ratios/companies/{company_id}/calculate")
    assert comp_calc.status_code == 200
    hist = client.get(
        f"/api/v1/ratios/companies/{company_id}/history",
        params={"ratio_id": "roe", "reporting_basis": "consolidated"},
    ).json()
    assert len(hist) == 2
    assert hist[0]["ratio"]["status"] == "insufficient_data"  # FY2025 lacked PAT
    assert hist[1]["ratio"]["status"] == "calculated"


def test_zero_denominator_negative_equity_and_unit_mismatch(client: TestClient) -> None:
    company_id, source_id, ret_id, norm_id = _seed_company_and_source(client)

    # Quarterly standalone period with zero revenue, negative equity, and unit mismatch on EPS
    q1 = _add_period_with_items(
        client,
        company_id=company_id,
        source_id=source_id,
        ret_id=ret_id,
        norm_id=norm_id,
        start="2025-04-01",
        end="2025-06-30",
        fy="FY2026",
        freq="quarterly",
        basis="standalone",
        published_at=None,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Revenue",
                "reported_value": "0.0000",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "-40.0000",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "weighted_average_diluted_shares",
                "original_label": "Shares",
                "reported_value": "10000000",
                "unit": "units",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Total Equity",
                "reported_value": "-200.0000",
                "unit": "crores",
            },
        ],
    )

    by_id = {
        r["ratio_id"]: r
        for r in client.post(f"/api/v1/ratios/financial-periods/{q1}/calculate").json()
    }
    assert by_id["net_profit_margin"]["status"] == "not_calculable"
    assert by_id["net_profit_margin"]["period_frequency"] == "quarterly"
    assert by_id["eps"]["status"] == "insufficient_data"  # crores vs units mismatch
    assert by_id["roe"]["status"] == "calculated"
    assert Decimal(by_id["roe"]["ratio_value"]) == Decimal("0.200000")  # -40 / -200
    assert "negative" in by_id["roe"]["explanation"].lower()
    # Non-blocking warning (missing published_at) is preserved
    assert any(
        w["rule_id"] == "PRV_PUBLICATION_DATE"
        for w in by_id["roe"]["validation_refs_json"]["warnings"]
    )


def test_quality_gating_blocks_affected_ratios_and_recalculates_cleanly(
    client: TestClient,
    db_session: Session,
) -> None:
    company_id, source_id, ret_id, norm_id = _seed_company_and_source(client)

    # Balance sheet fails accounting identity (5000 != 4500); income statement is valid
    p_id = _add_period_with_items(
        client,
        company_id=company_id,
        source_id=source_id,
        ret_id=ret_id,
        norm_id=norm_id,
        start="2025-04-01",
        end="2026-03-31",
        fy="FY2026",
        freq="annual",
        basis="consolidated",
        published_at="2026-05-15T10:00:00Z",
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Revenue",
                "reported_value": "1000.0000",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "100.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "original_label": "Total Assets",
                "reported_value": "5000.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity_and_liabilities",
                "original_label": "Total Equity & Liabilities",
                "reported_value": "4500.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "current_assets",
                "original_label": "Current Assets",
                "reported_value": "600.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "current_liabilities",
                "original_label": "Current Liabilities",
                "reported_value": "300.0000",
                "unit": "crores",
            },
        ],
    )

    by_id = {
        r["ratio_id"]: r
        for r in client.post(f"/api/v1/ratios/financial-periods/{p_id}/calculate").json()
    }
    # Pure IS ratio is NOT blocked by BS identity error
    assert by_id["net_profit_margin"]["status"] == "calculated"
    assert Decimal(by_id["net_profit_margin"]["ratio_value"]) == Decimal("0.100000")
    # BS ratios ARE blocked
    assert by_id["current_ratio"]["status"] == "blocked_by_quality"
    assert by_id["roa"]["status"] == "blocked_by_quality"

    # Now simulate retrieval failure -> blocks ALL ratios on recalculation
    ret_row = db_session.get(SourceRetrieval, UUID(ret_id))
    assert ret_row is not None
    ret_row.retrieval_status = "failed"
    ret_row.error_detail = "corrupted filing"
    db_session.commit()
    client.post(f"/api/v1/quality/financial-periods/{p_id}/validate")

    recalc = {
        r["ratio_id"]: r
        for r in client.post(f"/api/v1/ratios/financial-periods/{p_id}/calculate").json()
    }
    assert recalc["net_profit_margin"]["status"] == "blocked_by_quality"
    assert recalc["current_ratio"]["status"] == "blocked_by_quality"

    # Catalogue endpoint works
    cat = client.get("/api/v1/ratios/catalogue")
    assert cat.status_code == 200
    assert len(cat.json()) == 16
