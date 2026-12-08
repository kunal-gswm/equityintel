"""Deterministic tests for financial growth and trend analytics."""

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
from app.ratios.models import RatioResult


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_growth.db"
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
            "legal_name": "Growth Test Corp Ltd",
            "common_name": "Growth Test",
            "allow_duplicate_name": True,
        },
    ).json()["id"]
    source_id = client.post(
        "/api/v1/provenance/sources",
        json={
            "provider_name": f"Filing Feed {company_id[:8]}",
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


def _add_period(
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
    items: list[dict[str, object]],
    currency: str = "INR",
    published_at: str | None = "2026-05-15T10:00:00Z",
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
            "currency": currency,
            "data_source_id": source_id,
            "retrieval_id": ret_id,
            "normalized_record_id": norm_id,
        },
    ).json()["id"]
    resp = client.post(f"/api/v1/financials/periods/{pid}/line-items", json={"items": items})
    assert resp.status_code == 201
    return pid


def test_all_9_annual_growth_metrics_and_fcf_sign_convention(
    client: TestClient,
    db_session: Session,
) -> None:
    company_id, source_id, ret_id, norm_id = _seed_company_and_source(client)

    # FY2025: capex reported as negative outflow (-100), FCF = 300 - 100 = 200
    p1 = _add_period(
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
                "metric_key": "ebit",
                "original_label": "EBIT",
                "reported_value": "200.0000",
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
                "statement_type": "income_statement",
                "metric_key": "weighted_average_diluted_shares",
                "original_label": "Shares",
                "reported_value": "10.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "original_label": "Assets",
                "reported_value": "2000.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Equity",
                "reported_value": "1000.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_debt",
                "original_label": "Debt",
                "reported_value": "500.0000",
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
                "metric_key": "capital_expenditure",
                "original_label": "Capex",
                "reported_value": "-100.0000",
                "unit": "crores",
            },
        ],
    )

    # FY2026: capex reported as positive magnitude (+150), FCF = 450 - 150 = 300
    p2 = _add_period(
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
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Revenue",
                "reported_value": "1250.0000",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "ebit",
                "original_label": "EBIT",
                "reported_value": "260.0000",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "150.0000",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "weighted_average_diluted_shares",
                "original_label": "Shares",
                "reported_value": "10.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "original_label": "Assets",
                "reported_value": "2200.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Equity",
                "reported_value": "1200.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_debt",
                "original_label": "Debt",
                "reported_value": "400.0000",
                "unit": "crores",
            },
            {
                "statement_type": "cash_flow",
                "metric_key": "operating_cash_flow",
                "original_label": "CFO",
                "reported_value": "450.0000",
                "unit": "crores",
            },
            {
                "statement_type": "cash_flow",
                "metric_key": "capital_expenditure",
                "original_label": "Capex",
                "reported_value": "150.0000",
                "unit": "crores",
            },
        ],
    )

    # Calculate T11 ratios first so T12 reads T11 EPS (10 -> 15 = +50%)
    client.post(f"/api/v1/ratios/companies/{company_id}/calculate")
    eps_before = (
        db_session.query(RatioResult)
        .filter(RatioResult.financial_period_id == UUID(p2), RatioResult.ratio_id == "eps")
        .one()
        .ratio_value
    )

    growth_resp = client.post(f"/api/v1/growth/financial-periods/{p2}/calculate")
    assert growth_resp.status_code == 200
    by_id = {g["metric_id"]: g for g in growth_resp.json()}
    assert len(by_id) == 9
    assert all(g["growth_type"] == "annual_yoy" for g in by_id.values())
    assert all(g["comparison_period_id"] == p1 for g in by_id.values())

    assert Decimal(by_id["revenue_growth"]["growth_pct"]) == Decimal("25.0000")
    assert Decimal(by_id["operating_profit_growth"]["growth_pct"]) == Decimal("30.0000")
    assert Decimal(by_id["net_profit_growth"]["growth_pct"]) == Decimal("50.0000")
    assert Decimal(by_id["eps_growth"]["growth_pct"]) == Decimal("50.0000")
    assert Decimal(by_id["total_assets_growth"]["growth_pct"]) == Decimal("10.0000")
    assert Decimal(by_id["total_equity_growth"]["growth_pct"]) == Decimal("20.0000")
    assert Decimal(by_id["total_debt_growth"]["growth_pct"]) == Decimal("-20.0000")
    assert Decimal(by_id["operating_cash_flow_growth"]["growth_pct"]) == Decimal("50.0000")
    assert Decimal(by_id["free_cash_flow_growth"]["growth_pct"]) == Decimal("50.0000")

    # Source statements and T11 ratios remain unchanged
    assert (
        db_session.query(FinancialLineItem)
        .filter(
            FinancialLineItem.financial_period_id == UUID(p1),
            FinancialLineItem.metric_key == "capital_expenditure",
        )
        .one()
        .reported_value
        == Decimal("-100.0000")
    )
    assert (
        db_session.query(RatioResult)
        .filter(RatioResult.financial_period_id == UUID(p2), RatioResult.ratio_id == "eps")
        .one()
        .ratio_value
        == eps_before
    )


def test_qoq_yoy_hoh_and_missing_comparison_period_rules(client: TestClient) -> None:
    company_id, source_id, ret_id, norm_id = _seed_company_and_source(client)

    # Quarterly standalone: Q4 FY25 and Q1 FY26 -> QoQ works, YoY has no Q1 FY25 comparison
    _add_period(
        client,
        company_id=company_id,
        source_id=source_id,
        ret_id=ret_id,
        norm_id=norm_id,
        start="2025-01-01",
        end="2025-03-31",
        fy="FY2025",
        freq="quarterly",
        basis="standalone",
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Rev",
                "reported_value": "100.0000",
                "unit": "crores",
            }
        ],
    )
    q1_26 = _add_period(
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
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Rev",
                "reported_value": "120.0000",
                "unit": "crores",
            }
        ],
    )
    # Consolidated Q1 FY25 must NOT be used for standalone Q1 FY26 YoY
    _add_period(
        client,
        company_id=company_id,
        source_id=source_id,
        ret_id=ret_id,
        norm_id=norm_id,
        start="2024-04-01",
        end="2024-06-30",
        fy="FY2025",
        freq="quarterly",
        basis="consolidated",
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Rev",
                "reported_value": "80.0000",
                "unit": "crores",
            }
        ],
    )

    q_res = client.post(f"/api/v1/growth/financial-periods/{q1_26}/calculate").json()
    rev_qoq = next(
        g for g in q_res if g["metric_id"] == "revenue_growth" and g["growth_type"] == "qoq"
    )
    rev_yoy = next(
        g for g in q_res if g["metric_id"] == "revenue_growth" and g["growth_type"] == "yoy"
    )
    assert Decimal(rev_qoq["growth_pct"]) == Decimal("20.0000")
    assert rev_yoy["status"] == "insufficient_data"
    assert rev_yoy["comparison_period_id"] is None

    # Half-yearly: H1 FY26 and H2 FY26 -> H2 FY26 HoH = +50%
    _add_period(
        client,
        company_id=company_id,
        source_id=source_id,
        ret_id=ret_id,
        norm_id=norm_id,
        start="2025-04-01",
        end="2025-09-30",
        fy="FY2026",
        freq="half_yearly",
        basis="standalone",
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Rev",
                "reported_value": "200.0000",
                "unit": "crores",
            }
        ],
    )
    h2_26 = _add_period(
        client,
        company_id=company_id,
        source_id=source_id,
        ret_id=ret_id,
        norm_id=norm_id,
        start="2025-10-01",
        end="2026-03-31",
        fy="FY2026",
        freq="half_yearly",
        basis="standalone",
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Rev",
                "reported_value": "300.0000",
                "unit": "crores",
            }
        ],
    )
    h_res = client.post(f"/api/v1/growth/financial-periods/{h2_26}/calculate").json()
    rev_hoh = next(
        g for g in h_res if g["metric_id"] == "revenue_growth" and g["growth_type"] == "hoh"
    )
    assert Decimal(rev_hoh["growth_pct"]) == Decimal("50.0000")


def test_zero_negative_sign_change_small_base_unit_mismatch_and_gating(
    client: TestClient,
    db_session: Session,
) -> None:
    company_id, source_id, ret_id, norm_id = _seed_company_and_source(client)

    _add_period(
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
        published_at=None,  # Non-blocking warning
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Rev",
                "reported_value": "0.0000",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "ebit",
                "original_label": "EBIT",
                "reported_value": "-50.0000",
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
                "original_label": "Assets",
                "reported_value": "10.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Equity",
                "reported_value": "100.0000",
                "unit": "crores",
            },
        ],
    )

    p2 = _add_period(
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
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Rev",
                "reported_value": "100.0000",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "ebit",
                "original_label": "EBIT",
                "reported_value": "25.0000",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "-50.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "original_label": "Assets",
                "reported_value": "100.0000",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Equity",
                "reported_value": "1500.0000",
                "unit": "lakhs",
            },
        ],
    )

    by_id = {
        g["metric_id"]: g
        for g in client.post(f"/api/v1/growth/financial-periods/{p2}/calculate").json()
    }
    assert by_id["revenue_growth"]["status"] == "not_calculable"  # 0 base
    assert by_id["operating_profit_growth"]["status"] == "not_meaningful"  # negative base
    assert by_id["operating_profit_growth"]["inputs_json"]["absolute_change"] == "75.0000"
    assert by_id["net_profit_growth"]["status"] == "calculated"
    assert Decimal(by_id["net_profit_growth"]["growth_pct"]) == Decimal("-150.0000")
    assert "sign_change" in by_id["net_profit_growth"]["explanation"]
    assert by_id["total_assets_growth"]["status"] == "calculated"
    assert Decimal(by_id["total_assets_growth"]["growth_pct"]) == Decimal("900.0000")
    assert "small" in by_id["total_assets_growth"]["explanation"].lower()
    assert by_id["total_equity_growth"]["status"] == "insufficient_data"  # crores vs lakhs
    assert any(
        w["rule_id"] == "PRV_PUBLICATION_DATE"
        for w in by_id["net_profit_growth"]["validation_refs_json"]["warnings"]
    )

    # Simulate retrieval failure -> blocks all growth metrics on recalculation
    ret_row = db_session.get(SourceRetrieval, UUID(ret_id))
    assert ret_row is not None
    ret_row.retrieval_status = "failed"
    ret_row.error_detail = "bad checksum"
    db_session.commit()
    client.post(f"/api/v1/quality/companies/{company_id}/validate")

    recalc = client.post(f"/api/v1/growth/financial-periods/{p2}/calculate").json()
    assert all(g["status"] == "blocked_by_quality" for g in recalc)

    # Catalogue & history endpoints
    assert len(client.get("/api/v1/growth/catalogue").json()) == 9
    hist = client.get(
        f"/api/v1/growth/companies/{company_id}/history",
        params={"metric_id": "revenue_growth", "growth_type": "annual_yoy"},
    ).json()
    assert len(hist) == 1
