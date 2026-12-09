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
from app.main import create_app
from app.market_data.models import MarketObservation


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
