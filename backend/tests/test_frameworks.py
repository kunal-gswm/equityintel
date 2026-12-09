"""Deterministic tests for T17 investor-principle assessment frameworks."""

from collections.abc import Generator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import Base, create_db_engine, create_session_factory, get_db
from app.financials.models import FinancialPeriod
from app.frameworks.catalogue import CRITERION_CATALOGUE, CRITERION_THRESHOLDS
from app.growth.models import GrowthResult
from app.main import create_app
from app.market_data.models import MarketObservation
from app.valuations.models import ValuationRun


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_frameworks.db"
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


def _seed_company_security_provenance(
    client: TestClient,
    name: str,
    *,
    sector: str | None,
    symbol: str,
    isin: str,
) -> tuple[str, str, str, str, str]:
    company_id = client.post(
        "/api/v1/securities/companies",
        json={
            "legal_name": f"{name} Ltd",
            "common_name": name,
            "sector": sector,
            "allow_duplicate_name": True,
        },
    ).json()["id"]
    sec_id = client.post(
        "/api/v1/securities",
        json={
            "company_id": company_id,
            "exchange": "NSE",
            "symbol": symbol,
            "series": "EQ",
            "isin": isin,
            "security_type": "EQUITY",
            "listing_status": "ACTIVE",
        },
    ).json()["id"]
    source_id = client.post(
        "/api/v1/provenance/sources",
        json={
            "provider_name": f"Filing Source {company_id[:8]}",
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
    return company_id, sec_id, source_id, ret["id"], norm["id"]


def _add_period(
    client: TestClient,
    company_id: str,
    source_id: str,
    ret_id: str,
    norm_id: str,
    *,
    period_start: str,
    period_end: str,
    fiscal_year: str,
    published_at: str,
    items: list[dict[str, str]],
    validate: bool = True,
    calculate_ratios: bool = True,
    calculate_growth: bool = False,
) -> str:
    resp = client.post(
        "/api/v1/financials/periods",
        json={
            "company_id": company_id,
            "period_start": period_start,
            "period_end": period_end,
            "fiscal_year": fiscal_year,
            "reporting_frequency": "annual",
            "reporting_basis": "consolidated",
            "published_at": published_at,
            "currency": "INR",
            "data_source_id": source_id,
            "retrieval_id": ret_id,
            "normalized_record_id": norm_id,
        },
    )
    assert resp.status_code == 201, resp.text
    period_id = resp.json()["id"]
    if items:
        ir = client.post(
            f"/api/v1/financials/periods/{period_id}/line-items",
            json={"items": items},
        )
        assert ir.status_code == 201, ir.text
    if validate:
        vr = client.post(f"/api/v1/quality/financial-periods/{period_id}/validate")
        assert vr.status_code == 200, vr.text
    if calculate_ratios:
        rr = client.post(f"/api/v1/ratios/financial-periods/{period_id}/calculate")
        assert rr.status_code == 200, rr.text
    if calculate_growth:
        gr = client.post(f"/api/v1/growth/financial-periods/{period_id}/calculate")
        assert gr.status_code == 200, gr.text
    return period_id


def _seed_market_price(
    db: Session,
    sec_id: str,
    src_id: str,
    ret_id: str,
    norm_id: str,
    *,
    trading_date: date,
    close_price: str,
) -> None:
    p = Decimal(close_price)
    db.add(
        MarketObservation(
            security_id=UUID(sec_id),
            data_source_id=UUID(src_id),
            retrieval_id=UUID(ret_id),
            normalized_record_id=UUID(norm_id),
            trading_date=trading_date,
            open=p,
            high=p,
            low=p,
            close=p,
            volume=100000,
            currency="INR",
            price_unit="INR_PER_SHARE",
            adjustment_policy="unadjusted",
            retrieved_at=datetime.now(UTC),
        )
    )
    db.commit()


def test_list_frameworks_catalogue(client: TestClient) -> None:
    resp = client.get("/api/v1/frameworks")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 4
    ids = [item["framework_id"] for item in data]
    assert ids == [
        "buffett_inspired",
        "graham_inspired",
        "lynch_inspired",
        "dimon_inspired_risk",
    ]
    for fw in data:
        assert "not an endorsement" in fw["disclaimer"].lower()
        assert fw["catalogue_version"] == "frameworks.v1"
        assert fw["revision"] == "1.0.0"
        assert len(fw["criteria"]) >= 4


def test_operating_company_full_assessment_and_no_composite_score(
    client: TestClient,
    db_session: Session,
) -> None:
    cid, sid, src, ret, norm = _seed_company_security_provenance(
        client, "Quality Op Co", sector="Manufacturing", symbol="QUALOP", isin="INE003A01001"
    )
    # FY2025 base year
    _add_period(
        client,
        cid,
        src,
        ret,
        norm,
        period_start="2024-04-01",
        period_end="2025-03-31",
        fiscal_year="FY2025",
        published_at="2025-05-15T10:00:00Z",
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Revenue",
                "reported_value": "800.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "100.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "weighted_average_diluted_shares",
                "original_label": "Diluted Shares",
                "reported_value": "10.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "original_label": "Total Assets",
                "reported_value": "700.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Total Equity",
                "reported_value": "500.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_liabilities",
                "original_label": "Total Liabilities",
                "reported_value": "200.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity_and_liabilities",
                "original_label": "Equity + Liabilities",
                "reported_value": "700.00",
                "unit": "crores",
            },
        ],
    )
    # FY2026 current year: Rev 1000 (+25%), PAT 150 (+50%), EBIT 200 (20% margin)
    # Equity 600 (Avg Equity 550 -> ROE 27.27%), Debt 100 (D/E 0.1667)
    # Interest 10 (IC 20.0x), CA 300 / CL 100 (CR 3.0x), OCF 180 >= PAT 150
    _add_period(
        client,
        cid,
        src,
        ret,
        norm,
        period_start="2025-04-01",
        period_end="2026-03-31",
        fiscal_year="FY2026",
        published_at="2026-05-15T10:00:00Z",
        calculate_growth=True,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Revenue",
                "reported_value": "1000.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "ebit",
                "original_label": "EBIT",
                "reported_value": "200.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "finance_costs",
                "original_label": "Finance Costs",
                "reported_value": "10.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_before_tax",
                "original_label": "PBT",
                "reported_value": "190.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "150.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "weighted_average_diluted_shares",
                "original_label": "Diluted Shares",
                "reported_value": "10.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "original_label": "Total Assets",
                "reported_value": "800.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Total Equity",
                "reported_value": "600.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_liabilities",
                "original_label": "Total Liabilities",
                "reported_value": "200.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity_and_liabilities",
                "original_label": "Equity + Liabilities",
                "reported_value": "800.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_debt",
                "original_label": "Debt",
                "reported_value": "100.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "current_assets",
                "original_label": "CA",
                "reported_value": "300.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "current_liabilities",
                "original_label": "CL",
                "reported_value": "100.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "cash_and_equivalents",
                "original_label": "Cash",
                "reported_value": "50.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "closing_diluted_shares",
                "original_label": "Closing Diluted Shares",
                "reported_value": "10.00",
                "unit": "crores",
            },
            {
                "statement_type": "cash_flow",
                "metric_key": "operating_cash_flow",
                "original_label": "OCF",
                "reported_value": "180.00",
                "unit": "crores",
            },
            {
                "statement_type": "cash_flow",
                "metric_key": "investing_cash_flow",
                "original_label": "ICF",
                "reported_value": "-50.00",
                "unit": "crores",
            },
            {
                "statement_type": "cash_flow",
                "metric_key": "financing_cash_flow",
                "original_label": "FCF",
                "reported_value": "-100.00",
                "unit": "crores",
            },
            {
                "statement_type": "cash_flow",
                "metric_key": "net_change_in_cash",
                "original_label": "Net Change",
                "reported_value": "30.00",
                "unit": "crores",
            },
        ],
    )
    # Market close = 90 -> P/E = 90/15 = 6.0 (<= 15), P/B = 90/60 = 1.5 (<= 1.5)
    # PEG = 6.0 / 50.0 = 0.12 (<= 1.0)
    _seed_market_price(
        db_session, sid, src, ret, norm, trading_date=date(2026, 6, 1), close_price="90.00"
    )

    # T15 P/E, P/B, FCFF DCF (intrinsic > 144 -> MOS >= 30% vs close 90)
    for m_id, assump in [
        ("pe", {}),
        ("pb", {}),
        (
            "fcff_dcf",
            {
                "forecast_years": 3,
                "revenue_growth_rates": ["0.10", "0.10", "0.10"],
                "ebit_margins": ["0.20", "0.20", "0.20"],
                "tax_rate": "0.25",
                "reinvestment_rates": ["0.30", "0.30", "0.30"],
                "equity_weight": "0.80",
                "debt_weight": "0.20",
                "cost_of_equity": "0.13125",
                "pre_tax_cost_of_debt": "0.10",
                "terminal_growth_rate": "0.04",
                "terminal_roic": "0.1333",
                "discounting_convention": "end_of_year",
            },
        ),
    ]:
        vr = client.post(
            f"/api/v1/valuations/companies/{cid}/calculate",
            json={"method_id": m_id, "valuation_date": "2026-06-01", "assumptions": assump},
        )
        assert vr.status_code == 201, vr.text
        assert vr.json()["status"] == "calculated", vr.json()

    # T16 Risk assessment with macro and stress inputs
    rk = client.post(
        f"/api/v1/risks/companies/{cid}/assess",
        json={
            "assessment_date": "2026-06-01",
            "security_id": sid,
            "macro_exposures": [
                {
                    "title": "Minimal FX exposure",
                    "description": "Domestic revenues with natural hedge.",
                    "likelihood": "low",
                    "impact": "low",
                    "source_reference": "Annual Report Note 42",
                }
            ],
            "governance_findings": [
                {
                    "title": "Clean governance profile",
                    "description": "No material related-party exceptions.",
                    "likelihood": "low",
                    "impact": "low",
                    "source_reference": "Corporate Governance Report",
                }
            ],
            "stress_assumptions": [
                {
                    "stress_type": "revenue_decline",
                    "shock_value": "-0.10",
                    "rationale": "10% cyclical demand stress",
                }
            ],
        },
    )
    assert rk.status_code == 201, rk.text

    # Run T17 Framework Assessment
    resp = client.post(
        f"/api/v1/frameworks/companies/{cid}/assess",
        json={"assessment_date": "2026-06-01", "security_id": sid},
    )
    assert resp.status_code == 201, resp.text
    run = resp.json()

    # No composite investor score or buy/sell field
    assert "composite_score" not in run
    assert "recommendation" not in run
    assert "composite_score" not in run["summary_json"]
    assert run["template_id"] == "non_financial_operating_company"

    # Lender credit fortress excluded for operating company
    na_ids = {item["criterion_id"] for item in run["not_applicable_criteria_json"]}
    assert na_ids == {"DIM_CREDIT_AND_CAPITAL_FORTRESS"}

    results = {r["criterion_id"]: r for r in run["results"]}
    assert len(results) == 17

    assert results["BUF_PROFITABILITY_CONSISTENCY"]["status"] == "pass"
    assert results["BUF_ROE_AND_CAPITAL_EFFICIENCY"]["status"] == "pass"
    assert results["BUF_DEBT_AND_INTEREST_COVERAGE"]["status"] == "pass"
    assert results["BUF_OCF_AND_EARNINGS_QUALITY"]["status"] == "pass"
    assert results["BUF_RESILIENCE_AND_GROWTH"]["status"] == "pass"

    assert results["GRH_FINANCIAL_STRENGTH_LIQUIDITY"]["status"] == "pass"
    assert results["GRH_EARNINGS_CONSISTENCY"]["status"] == "pass"
    assert results["GRH_VALUATION_MULTIPLES"]["status"] == "pass"
    assert results["GRH_MARGIN_OF_SAFETY"]["status"] == "pass"

    assert results["LYN_REVENUE_AND_EARNINGS_GROWTH"]["status"] == "pass"
    # Only 1 YoY growth period exists (FY2025 -> FY2026), so >=2 growth history -> insufficient
    assert results["LYN_GROWTH_CONSISTENCY"]["status"] == "insufficient"
    assert results["LYN_DEBT_VS_PERFORMANCE"]["status"] == "pass"
    assert results["LYN_PEG_DISCIPLINE"]["status"] == "pass"

    assert results["DIM_LIQUIDITY_AND_FUNDING"]["status"] == "pass"
    assert results["DIM_LEVERAGE_AND_COVERAGE"]["status"] == "pass"
    assert results["DIM_GOVERNANCE_AND_DISCLOSURE"]["status"] == "pass"
    assert results["DIM_MACRO_AND_STRESS_RESILIENCE"]["status"] == "pass"

    # Append-only history, latest, and get by ID
    latest = client.get(f"/api/v1/frameworks/companies/{cid}/latest")
    assert latest.status_code == 200
    assert latest.json()["id"] == run["id"]

    by_id = client.get(f"/api/v1/frameworks/{run['id']}")
    assert by_id.status_code == 200
    assert by_id.json()["id"] == run["id"]

    hist = client.get(f"/api/v1/frameworks/companies/{cid}/history")
    assert hist.status_code == 200
    assert len(hist.json()) == 1


def test_lender_nbfc_applicability_and_valuation_gating(
    client: TestClient,
    db_session: Session,
) -> None:
    cid, sid, src, ret, norm = _seed_company_security_provenance(
        client, "Prime Bank", sector="Banking", symbol="PRMBK", isin="INE003A01002"
    )
    _add_period(
        client,
        cid,
        src,
        ret,
        norm,
        period_start="2025-04-01",
        period_end="2026-03-31",
        fiscal_year="FY2026",
        published_at="2026-05-15T10:00:00Z",
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Interest Income",
                "reported_value": "500.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "90.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "original_label": "Total Assets",
                "reported_value": "5000.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Total Equity",
                "reported_value": "600.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity_and_liabilities",
                "original_label": "Equity + Liabilities",
                "reported_value": "5000.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "closing_diluted_shares",
                "original_label": "Closing Shares",
                "reported_value": "10.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "gross_npa",
                "original_label": "GNPA",
                "reported_value": "1.20",
                "unit": "percentage",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "net_npa",
                "original_label": "NNPA",
                "reported_value": "0.35",
                "unit": "percentage",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "capital_adequacy_ratio",
                "original_label": "CRAR",
                "reported_value": "18.50",
                "unit": "percentage",
            },
        ],
    )
    _seed_market_price(
        db_session, sid, src, ret, norm, trading_date=date(2026, 6, 1), close_price="75.00"
    )
    # P/B = 75 / 60 = 1.25 (<= 1.5 -> pass)
    pb_resp = client.post(
        f"/api/v1/valuations/companies/{cid}/calculate",
        json={"method_id": "pb", "valuation_date": "2026-06-01"},
    )
    assert pb_resp.status_code == 201, pb_resp.text
    assert pb_resp.json()["status"] == "calculated"

    # T16 lender risk assessment
    rk = client.post(
        f"/api/v1/risks/companies/{cid}/assess",
        json={"assessment_date": "2026-06-01", "security_id": sid},
    )
    assert rk.status_code == 201, rk.text

    resp = client.post(
        f"/api/v1/frameworks/companies/{cid}/assess",
        json={"assessment_date": "2026-06-01", "security_id": sid},
    )
    assert resp.status_code == 201, resp.text
    run = resp.json()
    assert run["template_id"] == "lender_nbfc"

    na_ids = {item["criterion_id"] for item in run["not_applicable_criteria_json"]}
    assert na_ids == {
        "BUF_DEBT_AND_INTEREST_COVERAGE",
        "BUF_OCF_AND_EARNINGS_QUALITY",
        "GRH_FINANCIAL_STRENGTH_LIQUIDITY",
        "LYN_DEBT_VS_PERFORMANCE",
        "DIM_LEVERAGE_AND_COVERAGE",
    }

    results = {r["criterion_id"]: r for r in run["results"]}
    assert len(results) == 13
    assert results["BUF_PROFITABILITY_CONSISTENCY"]["status"] == "pass"  # NPM = 18% >= 15%
    assert results["GRH_VALUATION_MULTIPLES"]["status"] == "pass"  # Lender P/B = 1.25 <= 1.5
    assert results["DIM_CREDIT_AND_CAPITAL_FORTRESS"]["status"] == "pass"


def test_missing_evidence_and_t10_failure_prevent_pass(
    client: TestClient,
) -> None:
    cid, sid, src, ret, norm = _seed_company_security_provenance(
        client, "Broken Quality Co", sector="Manufacturing", symbol="BRKCO", isin="INE003A01003"
    )
    # Deliberately omit T10 validation and post unbalanced balance sheet
    _add_period(
        client,
        cid,
        src,
        ret,
        norm,
        period_start="2025-04-01",
        period_end="2026-03-31",
        fiscal_year="FY2026",
        published_at="2026-05-15T10:00:00Z",
        validate=True,
        calculate_ratios=True,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Revenue",
                "reported_value": "1000.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "ebit",
                "original_label": "EBIT",
                "reported_value": "200.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "original_label": "Assets",
                "reported_value": "900.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Equity",
                "reported_value": "400.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity_and_liabilities",
                "original_label": "E+L",
                "reported_value": "700.00",
                "unit": "crores",
            },
        ],
    )

    resp = client.post(
        f"/api/v1/frameworks/companies/{cid}/assess",
        json={"assessment_date": "2026-06-01", "security_id": sid},
    )
    assert resp.status_code == 201, resp.text
    run = resp.json()
    results = {r["criterion_id"]: r for r in run["results"]}
    # Balance sheet failed T10 identity -> balance-sheet/mixed criteria cannot pass
    assert results["GRH_FINANCIAL_STRENGTH_LIQUIDITY"]["status"] == "insufficient"
    failed_rules = [
        x["rule_id"]
        for x in results["GRH_FINANCIAL_STRENGTH_LIQUIDITY"]["validation_refs_json"].get(
            "rules", []
        )
        if x["status"] == "failed" and x["severity"] == "error"
    ]
    assert "FIN_BS_ACCOUNTING_IDENTITY" in failed_rules
    assert results["BUF_ROE_AND_CAPITAL_EFFICIENCY"]["status"] == "insufficient"
    assert results["LYN_DEBT_VS_PERFORMANCE"]["status"] == "insufficient"
    # Unrelated income_statement criterion still passes (20% EBIT margin)
    assert results["BUF_PROFITABILITY_CONSISTENCY"]["status"] == "pass"
    # Missing valuation/risk/growth -> all insufficient, never pass
    assert results["GRH_MARGIN_OF_SAFETY"]["status"] == "insufficient"
    assert results["DIM_LIQUIDITY_AND_FUNDING"]["status"] == "insufficient"
    for r in run["results"]:
        if r["missing_evidence_json"]:
            assert r["status"] != "pass"


def test_unresolved_classification_and_not_found_errors(client: TestClient) -> None:
    cid, _, _, _, _ = _seed_company_security_provenance(
        client, "Unknown Sector Co", sector=None, symbol="UNKCO", isin="INE003A01004"
    )
    r422 = client.post(
        f"/api/v1/frameworks/companies/{cid}/assess",
        json={"assessment_date": "2026-06-01"},
    )
    assert r422.status_code == 422

    fake_id = str(uuid4())
    assert (
        client.post(
            f"/api/v1/frameworks/companies/{fake_id}/assess",
            json={"assessment_date": "2026-06-01"},
        ).status_code
        == 404
    )
    assert client.get(f"/api/v1/frameworks/companies/{fake_id}/latest").status_code == 404
    assert client.get(f"/api/v1/frameworks/{fake_id}").status_code == 404


def test_alembic_0015_upgrade_and_downgrade_sqlite(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "alembic_0015.db"
    monkeypatch.setenv("EQUITYINTEL_DATABASE_URL", f"sqlite:///{db_file}")
    get_settings.cache_clear()
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))

    try:
        command.upgrade(cfg, "head")
        engine = create_db_engine(f"sqlite:///{db_file}")
        tables = set(inspect(engine).get_table_names())
        assert "framework_assessment_runs" in tables
        assert "framework_criterion_results" in tables
        engine.dispose()

        command.downgrade(cfg, "base")
        engine = create_db_engine(f"sqlite:///{db_file}")
        tables_after = set(inspect(engine).get_table_names())
        assert "framework_assessment_runs" not in tables_after
        assert "framework_criterion_results" not in tables_after
        engine.dispose()
    finally:
        get_settings.cache_clear()


def test_historical_growth_temporal_and_basis_isolation(
    client: TestClient,
    db_session: Session,
) -> None:
    cid, sid, src, ret, norm = _seed_company_security_provenance(
        client, "Growth Isolation Co", sector="Manufacturing", symbol="GRWISO", isin="INE003A01005"
    )
    # Consolidated FY24, FY25, FY26 (eligible <= 2026-06-01), plus FY27 published after 2026-06-01
    p24 = _add_period(
        client,
        cid,
        src,
        ret,
        norm,
        period_start="2023-04-01",
        period_end="2024-03-31",
        fiscal_year="FY2024",
        published_at="2024-05-15T10:00:00Z",
        calculate_ratios=False,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Rev",
                "reported_value": "600.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "50.00",
                "unit": "crores",
            },
        ],
    )
    p25 = _add_period(
        client,
        cid,
        src,
        ret,
        norm,
        period_start="2024-04-01",
        period_end="2025-03-31",
        fiscal_year="FY2025",
        published_at="2025-05-15T10:00:00Z",
        calculate_ratios=True,
        calculate_growth=True,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Rev",
                "reported_value": "700.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "70.00",
                "unit": "crores",
            },
        ],
    )
    p26 = _add_period(
        client,
        cid,
        src,
        ret,
        norm,
        period_start="2025-04-01",
        period_end="2026-03-31",
        fiscal_year="FY2026",
        published_at="2026-05-15T10:00:00Z",
        calculate_ratios=True,
        calculate_growth=True,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Rev",
                "reported_value": "900.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "100.00",
                "unit": "crores",
            },
        ],
    )

    # Future-published FY27 period (period_end <= 2026-06-01? No, even if period_end=2026-05-01,
    # published_at is 2026-07-01 > assessment_date 2026-06-01)
    p_future = FinancialPeriod(
        company_id=UUID(cid),
        period_start=date(2025, 5, 1),
        period_end=date(2026, 4, 30),
        fiscal_year="FY2026_LATE",
        reporting_frequency="annual",
        reporting_basis="consolidated",
        published_at=datetime(2026, 7, 1, 10, 0, tzinfo=UTC),
        currency="INR",
        data_source_id=UUID(src),
        retrieval_id=UUID(ret),
        normalized_record_id=UUID(norm),
    )
    db_session.add(p_future)
    # Standalone period for mixing check
    p_sa_prev = FinancialPeriod(
        company_id=UUID(cid),
        period_start=date(2023, 4, 1),
        period_end=date(2024, 3, 31),
        fiscal_year="FY2024_SA",
        reporting_frequency="annual",
        reporting_basis="standalone",
        published_at=datetime(2024, 5, 15, 10, 0, tzinfo=UTC),
        currency="INR",
        data_source_id=UUID(src),
        retrieval_id=UUID(ret),
        normalized_record_id=UUID(norm),
    )
    p_sa_curr = FinancialPeriod(
        company_id=UUID(cid),
        period_start=date(2024, 4, 1),
        period_end=date(2025, 3, 31),
        fiscal_year="FY2025_SA",
        reporting_frequency="annual",
        reporting_basis="standalone",
        published_at=datetime(2025, 5, 15, 10, 0, tzinfo=UTC),
        currency="INR",
        data_source_id=UUID(src),
        retrieval_id=UUID(ret),
        normalized_record_id=UUID(norm),
    )
    db_session.add_all([p_sa_prev, p_sa_curr])
    db_session.flush()

    # Negative growth from future-published current period (must be excluded)
    db_session.add(
        GrowthResult(
            company_id=UUID(cid),
            current_period_id=p_future.id,
            comparison_period_id=UUID(p25),
            metric_id="net_profit_growth",
            growth_type="annual_yoy",
            reporting_basis="consolidated",
            currency="INR",
            unit="percentage",
            current_value=Decimal("10"),
            previous_value=Decimal("70"),
            growth_pct=Decimal("-85.7143"),
            status="calculated",
            inputs_json={},
            validation_refs_json={},
            catalogue_version="growth.v1",
        )
    )
    # Negative growth from standalone basis (must be excluded when consolidated is selected)
    db_session.add(
        GrowthResult(
            company_id=UUID(cid),
            current_period_id=p_sa_curr.id,
            comparison_period_id=p_sa_prev.id,
            metric_id="net_profit_growth",
            growth_type="annual_yoy",
            reporting_basis="standalone",
            currency="INR",
            unit="percentage",
            current_value=Decimal("10"),
            previous_value=Decimal("50"),
            growth_pct=Decimal("-80.00"),
            status="calculated",
            inputs_json={},
            validation_refs_json={},
            catalogue_version="growth.v1",
        )
    )
    # Growth whose comparison period is published after assessment_date (must be excluded)
    db_session.add(
        GrowthResult(
            company_id=UUID(cid),
            current_period_id=UUID(p26),
            comparison_period_id=p_future.id,
            metric_id="net_profit_growth",
            growth_type="annual_yoy",
            reporting_basis="consolidated",
            currency="INR",
            unit="percentage",
            current_value=Decimal("100"),
            previous_value=Decimal("120"),
            growth_pct=Decimal("-16.67"),
            status="calculated",
            inputs_json={},
            validation_refs_json={},
            catalogue_version="growth.v1",
        )
    )
    db_session.commit()

    resp = client.post(
        f"/api/v1/frameworks/companies/{cid}/assess",
        json={
            "assessment_date": "2026-06-01",
            "security_id": sid,
            "framework_ids": ["lynch_inspired"],
        },
    )
    assert resp.status_code == 201, resp.text
    run = resp.json()
    res = {r["criterion_id"]: r for r in run["results"]}
    # Only the 2 eligible consolidated growths (p26/p25 = +42.8571% and p25/p24 = +40%) remain
    # Ordered newest first -> [42.8571, 40.0] -> pass!
    assert res["LYN_GROWTH_CONSISTENCY"]["status"] == "pass"
    series = res["LYN_GROWTH_CONSISTENCY"]["evidence_json"][0]["net_profit_growth_history"]
    assert len(series) == 2
    assert Decimal(series[0]) > Decimal(series[1])
    assert p24 is not None


def test_margin_of_safety_date_and_security_alignment(
    client: TestClient,
    db_session: Session,
) -> None:
    cid, sid1, src, ret, norm = _seed_company_security_provenance(
        client, "MOS Align Co", sector="Manufacturing", symbol="MOSAL1", isin="INE003A01006"
    )
    sid2 = client.post(
        "/api/v1/securities",
        json={
            "company_id": cid,
            "exchange": "BSE",
            "symbol": "MOSAL2",
            "bse_security_code": "500106",
            "series": "A",
            "isin": "INE003A01006",
            "security_type": "EQUITY",
            "listing_status": "ACTIVE",
        },
    ).json()["id"]

    # Seed price on 2026-06-01 (90 -> MOS >= 30% pass) and newer price on 2026-06-10 (200 -> fail)
    _seed_market_price(
        db_session, sid1, src, ret, norm, trading_date=date(2026, 6, 1), close_price="90.00"
    )
    _seed_market_price(
        db_session, sid1, src, ret, norm, trading_date=date(2026, 6, 10), close_price="200.00"
    )

    # Seed ValuationRun on 2026-06-01 for sid1 (intrinsic = 150.00)
    v_sid1 = ValuationRun(
        company_id=UUID(cid),
        security_id=UUID(sid1),
        template_id="non_financial_operating_company",
        template_revision="1.0.0",
        suitability_tier="eligible",
        method_id="fcff_dcf",
        formula_version="fcff_dcf.v1",
        valuation_date=date(2026, 6, 1),
        price_date=date(2026, 6, 1),
        currency="INR",
        status="calculated",
        intrinsic_value_per_share=Decimal("150.00"),
        reported_inputs_json={},
        derived_metrics_json={},
        assumptions_json={},
        assumption_hash="a" * 64,
        outputs_json={},
        missing_inputs_json=[],
        warnings_json=[],
        limitations_json=[],
        validation_refs_json={},
        created_by="test",
    )
    db_session.add(v_sid1)
    db_session.commit()

    # 1 & 2: assessment_date (2026-06-15) != valuation_date (2026-06-01), newer close exists (200)
    r1 = client.post(
        f"/api/v1/frameworks/companies/{cid}/assess",
        json={
            "assessment_date": "2026-06-15",
            "security_id": sid1,
            "framework_ids": ["graham_inspired"],
        },
    ).json()
    mos1 = {r["criterion_id"]: r for r in r1["results"]}["GRH_MARGIN_OF_SAFETY"]
    assert mos1["status"] == "pass"
    assert mos1["provenance_refs_json"]["trading_date"] == "2026-06-01"
    assert mos1["provenance_refs_json"]["valuation_price_date"] == "2026-06-01"
    assert mos1["provenance_refs_json"]["security_id"] == sid1

    # 3: Assessment for sid2 must NOT pick sid1's ValuationRun
    r2 = client.post(
        f"/api/v1/frameworks/companies/{cid}/assess",
        json={
            "assessment_date": "2026-06-15",
            "security_id": sid2,
            "framework_ids": ["graham_inspired"],
        },
    ).json()
    mos2 = {r["criterion_id"]: r for r in r2["results"]}["GRH_MARGIN_OF_SAFETY"]
    assert mos2["status"] == "insufficient"

    # 4: Valuation with price_date lacking a matching MarketObservation -> insufficient
    v_missing_px = ValuationRun(
        company_id=UUID(cid),
        security_id=UUID(sid2),
        template_id="non_financial_operating_company",
        template_revision="1.0.0",
        suitability_tier="eligible",
        method_id="fcff_dcf",
        formula_version="fcff_dcf.v1",
        valuation_date=date(2026, 6, 5),
        price_date=date(2026, 6, 5),
        currency="INR",
        status="calculated",
        intrinsic_value_per_share=Decimal("150.00"),
        reported_inputs_json={},
        derived_metrics_json={},
        assumptions_json={},
        assumption_hash="b" * 64,
        outputs_json={},
        missing_inputs_json=[],
        warnings_json=[],
        limitations_json=[],
        validation_refs_json={},
        created_by="test",
    )
    db_session.add(v_missing_px)
    db_session.commit()

    r3 = client.post(
        f"/api/v1/frameworks/companies/{cid}/assess",
        json={
            "assessment_date": "2026-06-15",
            "security_id": sid2,
            "framework_ids": ["graham_inspired"],
        },
    ).json()
    mos3 = {r["criterion_id"]: r for r in r3["results"]}["GRH_MARGIN_OF_SAFETY"]
    assert mos3["status"] == "insufficient"
    assert "market.close_aligned" in mos3["missing_evidence_json"]


def test_non_positive_pe_and_pb_rejected_in_graham_and_lynch(
    client: TestClient,
    db_session: Session,
) -> None:
    cid, sid, src, ret, norm = _seed_company_security_provenance(
        client, "Neg Multiple Co", sector="Manufacturing", symbol="NEGM", isin="INE003A01007"
    )
    p1 = _add_period(
        client,
        cid,
        src,
        ret,
        norm,
        period_start="2024-04-01",
        period_end="2025-03-31",
        fiscal_year="FY2025",
        published_at="2025-05-15T10:00:00Z",
        calculate_ratios=True,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Rev",
                "reported_value": "500.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "50.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "weighted_average_diluted_shares",
                "original_label": "Shares",
                "reported_value": "10.00",
                "unit": "crores",
            },
        ],
    )
    _add_period(
        client,
        cid,
        src,
        ret,
        norm,
        period_start="2025-04-01",
        period_end="2026-03-31",
        fiscal_year="FY2026",
        published_at="2026-05-15T10:00:00Z",
        calculate_ratios=True,
        calculate_growth=True,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Rev",
                "reported_value": "600.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "60.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "weighted_average_diluted_shares",
                "original_label": "Shares",
                "reported_value": "10.00",
                "unit": "crores",
            },
        ],
    )
    assert p1 is not None

    for pe_val, pb_val in [(Decimal("-5.0"), Decimal("1.2")), (Decimal("0"), Decimal("0"))]:
        db_session.add(
            ValuationRun(
                company_id=UUID(cid),
                security_id=UUID(sid),
                template_id="non_financial_operating_company",
                template_revision="1.0.0",
                suitability_tier="eligible",
                method_id="pe",
                formula_version="pe.v1",
                valuation_date=date(2026, 6, 1),
                price_date=date(2026, 6, 1),
                currency="INR",
                status="calculated",
                multiple_value=pe_val,
                reported_inputs_json={},
                derived_metrics_json={},
                assumptions_json={},
                assumption_hash=f"pe{pe_val}".ljust(64, "0")[:64],
                outputs_json={},
                missing_inputs_json=[],
                warnings_json=[],
                limitations_json=[],
                validation_refs_json={},
                created_by="test",
            )
        )
        db_session.add(
            ValuationRun(
                company_id=UUID(cid),
                security_id=UUID(sid),
                template_id="non_financial_operating_company",
                template_revision="1.0.0",
                suitability_tier="eligible",
                method_id="pb",
                formula_version="pb.v1",
                valuation_date=date(2026, 6, 1),
                price_date=date(2026, 6, 1),
                currency="INR",
                status="calculated",
                multiple_value=pb_val,
                reported_inputs_json={},
                derived_metrics_json={},
                assumptions_json={},
                assumption_hash=f"pb{pb_val}".ljust(64, "0")[:64],
                outputs_json={},
                missing_inputs_json=[],
                warnings_json=[],
                limitations_json=[],
                validation_refs_json={},
                created_by="test",
            )
        )
        db_session.commit()

        resp = client.post(
            f"/api/v1/frameworks/companies/{cid}/assess",
            json={
                "assessment_date": "2026-06-01",
                "security_id": sid,
                "framework_ids": ["graham_inspired", "lynch_inspired"],
            },
        )
        assert resp.status_code == 201, resp.text
        res = {r["criterion_id"]: r for r in resp.json()["results"]}
        assert res["GRH_VALUATION_MULTIPLES"]["status"] == "fail"
        assert "not meaningful" in res["GRH_VALUATION_MULTIPLES"]["explanation"].lower()
        assert res["LYN_PEG_DISCIPLINE"]["status"] == "fail"
        assert "not meaningful" in res["LYN_PEG_DISCIPLINE"]["explanation"].lower()


def test_graham_earnings_consistency_requires_t10_validated_history(
    client: TestClient,
    db_session: Session,
) -> None:
    cid, sid, src, ret, norm = _seed_company_security_provenance(
        client, "Hist T10 Co", sector="Manufacturing", symbol="HT10", isin="INE003A01008"
    )
    # Historical FY2025 unvalidated
    _add_period(
        client,
        cid,
        src,
        ret,
        norm,
        period_start="2024-04-01",
        period_end="2025-03-31",
        fiscal_year="FY2025",
        published_at="2025-05-15T10:00:00Z",
        validate=False,
        calculate_ratios=False,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "80.00",
                "unit": "crores",
            },
        ],
    )
    # Current FY2026 validated
    _add_period(
        client,
        cid,
        src,
        ret,
        norm,
        period_start="2025-04-01",
        period_end="2026-03-31",
        fiscal_year="FY2026",
        published_at="2026-05-15T10:00:00Z",
        validate=True,
        calculate_ratios=False,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Rev",
                "reported_value": "500.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "100.00",
                "unit": "crores",
            },
        ],
    )
    r_unval = client.post(
        f"/api/v1/frameworks/companies/{cid}/assess",
        json={
            "assessment_date": "2026-06-01",
            "security_id": sid,
            "framework_ids": ["graham_inspired"],
        },
    ).json()
    ec_unval = {r["criterion_id"]: r for r in r_unval["results"]}["GRH_EARNINGS_CONSISTENCY"]
    assert ec_unval["status"] == "insufficient"
    assert "annual_periods_t10_validated(>=2)" in ec_unval["missing_evidence_json"]

    # Historical FY2024 with failed T10 income_statement rule -> also excluded
    _add_period(
        client,
        cid,
        src,
        ret,
        norm,
        period_start="2023-04-01",
        period_end="2024-03-31",
        fiscal_year="FY2024",
        published_at="2024-05-15T10:00:00Z",
        validate=True,
        calculate_ratios=False,
        items=[
            {
                "statement_type": "income_statement",
                "metric_key": "revenue_from_operations",
                "original_label": "Rev",
                "reported_value": "400.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "other_income",
                "original_label": "Other Income",
                "reported_value": "10.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "total_income",
                "original_label": "Total Income",
                "reported_value": "999.00",
                "unit": "crores",
            },
            {
                "statement_type": "income_statement",
                "metric_key": "profit_after_tax",
                "original_label": "PAT",
                "reported_value": "60.00",
                "unit": "crores",
            },
        ],
    )
    r_fail = client.post(
        f"/api/v1/frameworks/companies/{cid}/assess",
        json={
            "assessment_date": "2026-06-01",
            "security_id": sid,
            "framework_ids": ["graham_inspired"],
        },
    ).json()
    ec_fail = {r["criterion_id"]: r for r in r_fail["results"]}["GRH_EARNINGS_CONSISTENCY"]
    assert ec_fail["status"] == "insufficient"


def test_immutable_catalogue_snapshot_contains_definitions_and_thresholds(
    client: TestClient,
) -> None:
    cid, sid, _, _, _ = _seed_company_security_provenance(
        client, "Snapshot Co", sector="Manufacturing", symbol="SNAP", isin="INE003A01009"
    )
    resp = client.post(
        f"/api/v1/frameworks/companies/{cid}/assess",
        json={
            "assessment_date": "2026-06-01",
            "security_id": sid,
            "framework_ids": ["buffett_inspired"],
        },
    )
    assert resp.status_code == 201, resp.text
    snap = resp.json()["catalogue_snapshot_json"]
    assert snap["catalogue_version"] == "frameworks.v1"
    assert snap["catalogue_revision"] == "1.0.0"
    assert snap["template_id"] == "non_financial_operating_company"
    assert len(snap["frameworks"]) == 1
    assert snap["frameworks"][0]["framework_id"] == "buffett_inspired"
    assert len(snap["criteria"]) == 5
    for crit in snap["criteria"]:
        assert crit["framework_id"] == "buffett_inspired"
        assert crit["definition"]
        assert crit["evaluation_logic"]
        assert "thresholds" in crit
        assert crit["thresholds"] == CRITERION_THRESHOLDS[crit["criterion_id"]]


def test_complete_threshold_catalogue_and_snapshot_immutability(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert len(CRITERION_CATALOGUE) == 18
    for crit in CRITERION_CATALOGUE:
        assert crit.criterion_id in CRITERION_THRESHOLDS
        t = CRITERION_THRESHOLDS[crit.criterion_id]
        assert "insufficient" in t
        if "sector_variants" in t and "pass" not in t:
            # Sector-specific thresholds must still define pass/concern/fail per applicable variant
            variants = t["sector_variants"]
            assert any("pass" in v and "concern" in v and "fail" in v for v in variants.values())
        else:
            assert "pass" in t
            assert "concern" in t
            assert "fail" in t

    cid, sid, _, _, _ = _seed_company_security_provenance(
        client, "Immutable Snap Co", sector="Manufacturing", symbol="IMMSNP", isin="INE003A01010"
    )
    created = client.post(
        f"/api/v1/frameworks/companies/{cid}/assess",
        json={
            "assessment_date": "2026-06-01",
            "security_id": sid,
            "framework_ids": ["graham_inspired"],
        },
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["id"]
    orig_snap = created.json()["catalogue_snapshot_json"]

    # Simulate a later catalogue threshold change in memory
    mutated = dict(CRITERION_THRESHOLDS["GRH_MARGIN_OF_SAFETY"])
    mutated["pass"] = {"mos": {"op": "gte", "value": "0.50"}}
    monkeypatch.setitem(CRITERION_THRESHOLDS, "GRH_MARGIN_OF_SAFETY", mutated)

    fetched = client.get(f"/api/v1/frameworks/{run_id}")
    assert fetched.status_code == 200
    persisted_snap = fetched.json()["catalogue_snapshot_json"]
    assert persisted_snap == orig_snap
    mos_crit = next(
        c for c in persisted_snap["criteria"] if c["criterion_id"] == "GRH_MARGIN_OF_SAFETY"
    )
    assert mos_crit["thresholds"]["pass"] == {"mos": {"op": "gte", "value": "0.30"}}


def test_margin_of_safety_ambiguous_multi_security_requires_explicit_security(
    client: TestClient,
    db_session: Session,
) -> None:
    cid, sid1, src, ret, norm = _seed_company_security_provenance(
        client, "Multi Sec Co", sector="Manufacturing", symbol="MSEC1", isin="INE003A01011"
    )
    sid2_resp = client.post(
        "/api/v1/securities",
        json={
            "company_id": cid,
            "exchange": "BSE",
            "symbol": "MSEC2",
            "bse_security_code": "500111",
            "series": "A",
            "isin": "INE003A01011",
            "security_type": "EQUITY",
            "listing_status": "ACTIVE",
        },
    )
    assert sid2_resp.status_code == 201, sid2_resp.text
    sid2 = sid2_resp.json()["id"]

    # sid1: intrinsic 150 vs close 90 -> MOS 40% (pass)
    # sid2: intrinsic 100 vs close 120 -> MOS -20% (fail)
    _seed_market_price(
        db_session, sid1, src, ret, norm, trading_date=date(2026, 6, 1), close_price="90.00"
    )
    _seed_market_price(
        db_session, sid2, src, ret, norm, trading_date=date(2026, 6, 1), close_price="120.00"
    )
    for sec_id, intr, h in [
        (sid1, Decimal("150.00"), "1" * 64),
        (sid2, Decimal("100.00"), "2" * 64),
    ]:
        db_session.add(
            ValuationRun(
                company_id=UUID(cid),
                security_id=UUID(sec_id),
                template_id="non_financial_operating_company",
                template_revision="1.0.0",
                suitability_tier="eligible",
                method_id="fcff_dcf",
                formula_version="fcff_dcf.v1",
                valuation_date=date(2026, 6, 1),
                price_date=date(2026, 6, 1),
                currency="INR",
                status="calculated",
                intrinsic_value_per_share=intr,
                reported_inputs_json={},
                derived_metrics_json={},
                assumptions_json={},
                assumption_hash=h,
                outputs_json={},
                missing_inputs_json=[],
                warnings_json=[],
                limitations_json=[],
                validation_refs_json={},
                created_by="test",
            )
        )
    db_session.commit()

    # Without security_id: ambiguous -> insufficient (never falls back across securities)
    r_ambig = client.post(
        f"/api/v1/frameworks/companies/{cid}/assess",
        json={"assessment_date": "2026-06-01", "framework_ids": ["graham_inspired"]},
    )
    assert r_ambig.status_code == 201, r_ambig.text
    mos_ambig = {r["criterion_id"]: r for r in r_ambig.json()["results"]}["GRH_MARGIN_OF_SAFETY"]
    assert mos_ambig["status"] == "insufficient"
    assert "security_id" in mos_ambig["missing_evidence_json"]

    # With sid1 -> pass
    r_s1 = client.post(
        f"/api/v1/frameworks/companies/{cid}/assess",
        json={
            "assessment_date": "2026-06-01",
            "security_id": sid1,
            "framework_ids": ["graham_inspired"],
        },
    )
    mos_s1 = {r["criterion_id"]: r for r in r_s1.json()["results"]}["GRH_MARGIN_OF_SAFETY"]
    assert mos_s1["status"] == "pass"
    assert mos_s1["provenance_refs_json"]["security_id"] == sid1

    # With sid2 -> fail
    r_s2 = client.post(
        f"/api/v1/frameworks/companies/{cid}/assess",
        json={
            "assessment_date": "2026-06-01",
            "security_id": sid2,
            "framework_ids": ["graham_inspired"],
        },
    )
    mos_s2 = {r["criterion_id"]: r for r in r_s2.json()["results"]}["GRH_MARGIN_OF_SAFETY"]
    assert mos_s2["status"] == "fail"
    assert mos_s2["provenance_refs_json"]["security_id"] == sid2
