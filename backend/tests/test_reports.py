"""Deterministic tests for T18 structured non-AI research reports."""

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
from app.frameworks.models import FrameworkAssessmentRun
from app.main import create_app
from app.market_data.models import MarketObservation
from app.risks.models import RiskAssessmentRun
from app.technicals.models import TechnicalIndicatorResult
from app.valuations.models import ValuationRun


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_reports.db"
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


def _seed_market_and_technical(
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
    db.add(
        TechnicalIndicatorResult(
            security_id=UUID(sec_id),
            data_source_id=UUID(src_id),
            trading_date=trading_date,
            indicator_id="sma",
            parameter_key="period=20",
            parameters_json={"period": 20},
            adjustment_policy="unadjusted",
            value=Decimal("88.500000"),
            components_json=None,
            status="calculated",
            unit="INR_PER_SHARE",
            input_start_date=date(2026, 5, 1),
            input_end_date=trading_date,
            observation_count=20,
            retrieval_refs_json={"data_source_id": src_id},
            catalogue_version="technicals.v1",
        )
    )
    db.commit()


def test_valid_full_report_claim_separation_and_reproducibility(
    client: TestClient,
    db_session: Session,
) -> None:
    cid, sid, src, ret, norm = _seed_company_security_provenance(
        client, "Report Op Co", sector="Manufacturing", symbol="RPTOP", isin="INE004A01001"
    )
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
                "original_label": "Shares",
                "reported_value": "10.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "original_label": "Assets",
                "reported_value": "700.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Equity",
                "reported_value": "500.00",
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
                "original_label": "Interest",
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
                "original_label": "Shares",
                "reported_value": "10.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "original_label": "Assets",
                "reported_value": "800.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity",
                "original_label": "Equity",
                "reported_value": "600.00",
                "unit": "crores",
            },
            {
                "statement_type": "balance_sheet",
                "metric_key": "total_equity_and_liabilities",
                "original_label": "E+L",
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
                "original_label": "Closing Shares",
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
    today = date.today()
    today_str = today.isoformat()
    _seed_market_and_technical(
        db_session, sid, src, ret, norm, trading_date=today, close_price="90.00"
    )
    for m_id, assump in [
        ("pe", {}),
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
            json={
                "method_id": m_id,
                "valuation_date": today_str,
                "security_id": sid,
                "assumptions": assump,
            },
        )
        assert vr.status_code == 201, vr.text

    rk = client.post(
        f"/api/v1/risks/companies/{cid}/assess",
        json={"assessment_date": today_str, "security_id": sid},
    )
    assert rk.status_code == 201, rk.text

    fw = client.post(
        f"/api/v1/frameworks/companies/{cid}/assess",
        json={"assessment_date": today_str, "security_id": sid},
    )
    assert fw.status_code == 201, fw.text

    payload = {
        "as_of_date": today_str,
        "security_id": sid,
        "analyst_notes": {
            "executive_summary": "Analyst note: steady margin expansion observed.",
        },
        "created_by": "analyst_1",
    }
    r1 = client.post(f"/api/v1/reports/companies/{cid}/generate", json=payload)
    assert r1.status_code == 201, r1.text
    rep = r1.json()
    assert rep["template_id"] == "non_financial_operating_company"
    assert rep["report_catalogue_version"] == "research_report.v1"
    assert "not personalized investment advice" in rep["disclaimer"].lower()
    assert rep["missing_data_json"] == []
    assert len(rep["sections"]) == 8
    assert [s["section_key"] for s in rep["sections"]] == [
        "cover",
        "executive_summary",
        "financial_analysis",
        "technical_analysis",
        "valuation",
        "investor_frameworks",
        "risk_register",
        "limitations_and_methodology",
    ]

    # Verify claim-type separation and source/unit/period traceability
    secs = {s["section_key"]: s for s in rep["sections"]}
    fin_claims = secs["financial_analysis"]["claims_json"]
    claim_types = {c["claim_type"] for c in fin_claims}
    assert {"reported_fact", "calculated_result", "interpretation"}.issubset(claim_types)
    for c in fin_claims:
        if c["claim_type"] in {"reported_fact", "calculated_result"}:
            assert c["period_or_date"] is not None
            assert c["source_ref"]

    val_claims = secs["valuation"]["claims_json"]
    assert any(c["claim_type"] == "analyst_assumption" for c in val_claims)
    exec_claims = secs["executive_summary"]["claims_json"]
    assert any(
        c["claim_type"] == "analyst_assumption" and "steady margin" in c["statement"]
        for c in exec_claims
    )

    # Reproducibility: regenerating with identical inputs yields identical content_checksum
    r2 = client.post(f"/api/v1/reports/companies/{cid}/generate", json=payload)
    assert r2.status_code == 201
    assert r2.json()["content_checksum"] == rep["content_checksum"]

    # Retrieval endpoints
    latest = client.get(f"/api/v1/reports/companies/{cid}/latest")
    assert latest.status_code == 200
    assert latest.json()["id"] == r2.json()["id"]

    by_id = client.get(f"/api/v1/reports/{rep['id']}")
    assert by_id.status_code == 200
    assert by_id.json()["content_checksum"] == rep["content_checksum"]

    hist = client.get(f"/api/v1/reports/companies/{cid}/history")
    assert hist.status_code == 200
    assert len(hist.json()) == 2


def test_missing_data_and_t10_quality_failures_surfaced(
    client: TestClient,
) -> None:
    cid, sid, src, ret, norm = _seed_company_security_provenance(
        client, "Broken Report Co", sector="Manufacturing", symbol="BRKRPT", isin="INE004A01002"
    )
    # Unbalanced balance sheet -> T10 FIN_BS_ACCOUNTING_IDENTITY fails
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
                "statement_type": "balance_sheet",
                "metric_key": "total_assets",
                "original_label": "Assets",
                "reported_value": "900.00",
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
        f"/api/v1/reports/companies/{cid}/generate",
        json={"as_of_date": "2026-06-01", "security_id": sid},
    )
    assert resp.status_code == 201, resp.text
    rep = resp.json()
    assert "FIN_BS_ACCOUNTING_IDENTITY" in rep["data_coverage_json"]["t10_failed_error_rules"]
    assert rep["data_coverage_json"]["financial_analysis"] == "blocked_by_quality"
    for item in [
        "market_observation",
        "technical_indicators",
        "valuation_runs",
        "framework_assessment_run",
        "risk_assessment_run",
    ]:
        assert item in rep["missing_data_json"]


def test_temporal_isolation_and_ambiguous_multi_security(
    client: TestClient,
    db_session: Session,
) -> None:
    cid, sid1, src, ret, norm = _seed_company_security_provenance(
        client, "Temporal Co", sector="Banking", symbol="TMPC1", isin="INE004A01003"
    )
    sid2 = client.post(
        "/api/v1/securities",
        json={
            "company_id": cid,
            "exchange": "BSE",
            "symbol": "TMPC2",
            "bse_security_code": "500403",
            "series": "A",
            "isin": "INE004A01003",
            "security_type": "EQUITY",
            "listing_status": "ACTIVE",
        },
    ).json()["id"]
    assert sid1 != sid2

    # Future financial period published after as_of_date (2026-06-01)
    db_session.add(
        FinancialPeriod(
            company_id=UUID(cid),
            period_start=date(2025, 4, 1),
            period_end=date(2026, 3, 31),
            fiscal_year="FY2026",
            reporting_frequency="annual",
            reporting_basis="consolidated",
            published_at=datetime(2026, 6, 15, 10, 0, tzinfo=UTC),
            currency="INR",
            data_source_id=UUID(src),
            retrieval_id=UUID(ret),
            normalized_record_id=UUID(norm),
        )
    )
    _seed_market_and_technical(
        db_session, sid1, src, ret, norm, trading_date=date(2026, 6, 10), close_price="120.00"
    )

    # Without security_id on multi-security company, and with future period + future market price
    resp = client.post(
        f"/api/v1/reports/companies/{cid}/generate",
        json={"as_of_date": "2026-06-01"},
    )
    assert resp.status_code == 201, resp.text
    rep = resp.json()
    assert rep["template_id"] == "lender_nbfc"
    assert rep["financial_period_id"] is None
    assert rep["security_id"] is None
    assert "security_id" in rep["missing_data_json"]
    assert "financial_period" in rep["missing_data_json"]
    assert rep["data_coverage_json"]["technical_analysis"] == "missing"


def test_invalid_requests_and_error_handling(client: TestClient) -> None:
    cid_unk, sid_unk, _, _, _ = _seed_company_security_provenance(
        client, "Unknown Sector Co", sector=None, symbol="UNKS", isin="INE004A01004"
    )
    assert (
        client.post(
            f"/api/v1/reports/companies/{cid_unk}/generate",
            json={"as_of_date": "2026-06-01"},
        ).status_code
        == 422
    )

    cid_other, _, _, _, _ = _seed_company_security_provenance(
        client, "Valid Sector Co", sector="Manufacturing", symbol="VALS", isin="INE004A01005"
    )
    assert (
        client.post(
            f"/api/v1/reports/companies/{cid_other}/generate",
            json={"as_of_date": "2026-06-01", "security_id": sid_unk},
        ).status_code
        == 422
    )

    fake_id = str(uuid4())
    assert (
        client.post(
            f"/api/v1/reports/companies/{fake_id}/generate",
            json={"as_of_date": "2026-06-01"},
        ).status_code
        == 404
    )
    assert client.get(f"/api/v1/reports/companies/{fake_id}/latest").status_code == 404
    assert client.get(f"/api/v1/reports/companies/{fake_id}/history").status_code == 404
    assert client.get(f"/api/v1/reports/{fake_id}").status_code == 404


def test_alembic_0016_upgrade_and_downgrade_sqlite(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "alembic_0016.db"
    monkeypatch.setenv("EQUITYINTEL_DATABASE_URL", f"sqlite:///{db_file}")
    get_settings.cache_clear()
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))

    try:
        command.upgrade(cfg, "head")
        engine = create_db_engine(f"sqlite:///{db_file}")
        tables = set(inspect(engine).get_table_names())
        assert "research_report_runs" in tables
        assert "research_report_sections" in tables
        engine.dispose()

        command.downgrade(cfg, "base")
        engine = create_db_engine(f"sqlite:///{db_file}")
        tables_after = set(inspect(engine).get_table_names())
        assert "research_report_runs" not in tables_after
        assert "research_report_sections" not in tables_after
        engine.dispose()
    finally:
        get_settings.cache_clear()


def _make_val_run(
    cid: str,
    sid: str,
    *,
    method_id: str,
    val_date: date,
    published_at: datetime | None,
    val: Decimal,
    h: str,
    financial_period_id: str | None = None,
) -> ValuationRun:
    return ValuationRun(
        company_id=UUID(cid),
        security_id=UUID(sid),
        financial_period_id=UUID(financial_period_id) if financial_period_id else None,
        template_id="non_financial_operating_company",
        template_revision="1.0.0",
        suitability_tier="eligible",
        method_id=method_id,
        formula_version=f"{method_id}.v1",
        valuation_date=val_date,
        published_at=published_at,
        currency="INR",
        status="calculated",
        multiple_value=val if method_id in {"pe", "pb"} else None,
        intrinsic_value_per_share=val if method_id in {"fcff_dcf", "residual_income"} else None,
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


def test_valuation_publication_time_gating(
    client: TestClient,
    db_session: Session,
) -> None:
    cid, sid, src, ret, norm = _seed_company_security_provenance(
        client, "Val Pub Gate Co", sector="Manufacturing", symbol="VPGC", isin="INE004A01006"
    )
    p_id = _add_period(
        client,
        cid,
        src,
        ret,
        norm,
        period_start="2025-04-01",
        period_end="2026-03-31",
        fiscal_year="FY2026",
        published_at="2026-05-15T10:00:00Z",
        validate=False,
        calculate_ratios=False,
        items=[],
    )
    # 1. Valuation dated <= as_of_date (2026-06-01) but published after (2026-06-15) -> excluded
    v_future_pub = _make_val_run(
        cid,
        sid,
        method_id="pe",
        val_date=date(2026, 6, 1),
        published_at=datetime(2026, 6, 15, 10, 0, tzinfo=UTC),
        val=Decimal("20.0"),
        h="a" * 64,
        financial_period_id=p_id,
    )
    # 2. Valuation with unknown published_at -> excluded
    v_null_pub = _make_val_run(
        cid,
        sid,
        method_id="pb",
        val_date=date(2026, 6, 1),
        published_at=None,
        val=Decimal("2.0"),
        h="b" * 64,
        financial_period_id=p_id,
    )
    db_session.add_all([v_future_pub, v_null_pub])
    db_session.commit()

    r1 = client.post(
        f"/api/v1/reports/companies/{cid}/generate",
        json={"as_of_date": "2026-06-01", "security_id": sid},
    ).json()
    assert r1["data_coverage_json"]["valuation"] == "missing"
    assert "valuation_published_after_as_of_date" in r1["missing_data_json"]
    assert "valuation_published_at_unknown" in r1["missing_data_json"]

    # 3. Older eligible PE run (val_date=2026-05-20, published_at=2026-05-15) -> selected
    v_eligible = _make_val_run(
        cid,
        sid,
        method_id="pe",
        val_date=date(2026, 5, 20),
        published_at=datetime(2026, 5, 15, 10, 0, tzinfo=UTC),
        val=Decimal("14.0"),
        h="c" * 64,
        financial_period_id=p_id,
    )
    db_session.add(v_eligible)
    db_session.commit()

    r2 = client.post(
        f"/api/v1/reports/companies/{cid}/generate",
        json={"as_of_date": "2026-06-01", "security_id": sid},
    ).json()
    assert r2["data_coverage_json"]["valuation"] == "complete"
    assert r2["input_snapshot_json"]["valuation_run_ids"] == {"pe": str(v_eligible.id)}
    assert r2["input_snapshot_json"]["valuation_runs"]["pe"]["published_at"] is not None


def test_risk_assessment_temporal_and_security_scope(
    client: TestClient,
    db_session: Session,
) -> None:
    cid, sid1, _, _, _ = _seed_company_security_provenance(
        client, "Risk Scope Co", sector="Manufacturing", symbol="RSKC1", isin="INE004A01007"
    )
    sid2 = client.post(
        "/api/v1/securities",
        json={
            "company_id": cid,
            "exchange": "BSE",
            "symbol": "RSKC2",
            "bse_security_code": "500407",
            "series": "A",
            "isin": "INE004A01007",
            "security_type": "EQUITY",
            "listing_status": "ACTIVE",
        },
    ).json()["id"]

    # Future-created risk run (assessment_date=2026-06-01, created_at=2026-06-20) -> excluded
    r_future = RiskAssessmentRun(
        company_id=UUID(cid),
        security_id=UUID(sid1),
        template_id="non_financial_operating_company",
        template_revision="1.0.0",
        assessment_date=date(2026, 6, 1),
        rule_set_id="risk_register.v1",
        assumptions_json={},
        assumption_hash="1" * 64,
        stress_results_json=[],
        validation_refs_json={},
        summary_json={},
        limitations_json=[],
        created_by="test",
        assessed_at=datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
        created_at=datetime(2026, 6, 20, 10, 0, tzinfo=UTC),
    )
    # Mismatched security risk run (sid2) -> excluded for sid1
    r_other_sec = RiskAssessmentRun(
        company_id=UUID(cid),
        security_id=UUID(sid2),
        template_id="non_financial_operating_company",
        template_revision="1.0.0",
        assessment_date=date(2026, 6, 1),
        rule_set_id="risk_register.v1",
        assumptions_json={},
        assumption_hash="2" * 64,
        stress_results_json=[],
        validation_refs_json={},
        summary_json={},
        limitations_json=[],
        created_by="test",
        assessed_at=datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
        created_at=datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
    )
    db_session.add_all([r_future, r_other_sec])
    db_session.commit()

    rep_none = client.post(
        f"/api/v1/reports/companies/{cid}/generate",
        json={"as_of_date": "2026-06-01", "security_id": sid1},
    ).json()
    assert rep_none["data_coverage_json"]["risk_register"] == "missing"
    assert rep_none["input_snapshot_json"]["risk_assessment_run_id"] is None

    # Company-wide run (security_id=None) -> eligible fallback
    r_company_wide = RiskAssessmentRun(
        company_id=UUID(cid),
        security_id=None,
        template_id="non_financial_operating_company",
        template_revision="1.0.0",
        assessment_date=date(2026, 6, 1),
        rule_set_id="risk_register.v1",
        assumptions_json={},
        assumption_hash="3" * 64,
        stress_results_json=[],
        validation_refs_json={},
        summary_json={},
        limitations_json=[],
        created_by="test",
        assessed_at=datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
        created_at=datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
    )
    db_session.add(r_company_wide)
    db_session.commit()

    rep_cw = client.post(
        f"/api/v1/reports/companies/{cid}/generate",
        json={"as_of_date": "2026-06-01", "security_id": sid1},
    ).json()
    assert rep_cw["data_coverage_json"]["risk_register"] == "complete"
    assert rep_cw["input_snapshot_json"]["risk_assessment_run_id"] == str(r_company_wide.id)

    # Matching security-specific run (sid1) takes priority over company-wide run
    r_match = RiskAssessmentRun(
        company_id=UUID(cid),
        security_id=UUID(sid1),
        template_id="non_financial_operating_company",
        template_revision="1.0.0",
        assessment_date=date(2026, 5, 25),
        rule_set_id="risk_register.v1",
        assumptions_json={},
        assumption_hash="4" * 64,
        stress_results_json=[],
        validation_refs_json={},
        summary_json={},
        limitations_json=[],
        created_by="test",
        assessed_at=datetime(2026, 5, 25, 10, 0, tzinfo=UTC),
        created_at=datetime(2026, 5, 25, 10, 0, tzinfo=UTC),
    )
    db_session.add(r_match)
    db_session.commit()

    rep_sec = client.post(
        f"/api/v1/reports/companies/{cid}/generate",
        json={"as_of_date": "2026-06-01", "security_id": sid1},
    ).json()
    assert rep_sec["input_snapshot_json"]["risk_assessment_run_id"] == str(r_match.id)


def test_framework_assessment_temporal_gating(
    client: TestClient,
    db_session: Session,
) -> None:
    cid, sid, _, _, _ = _seed_company_security_provenance(
        client, "FW Temp Co", sector="Manufacturing", symbol="FWTC", isin="INE004A01008"
    )
    # Future-created and future-evaluated framework runs -> excluded
    fw_future_created = FrameworkAssessmentRun(
        company_id=UUID(cid),
        template_id="non_financial_operating_company",
        template_revision="1.0.0",
        assessment_date=date(2026, 6, 1),
        catalogue_version="frameworks.v1",
        catalogue_revision="1.0.0",
        catalogue_snapshot_json={},
        not_applicable_criteria_json=[],
        summary_json={"total_evaluated": 0, "by_status": {}, "by_framework": {}},
        limitations_json=[],
        created_by="test",
        evaluated_at=datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
        created_at=datetime(2026, 6, 20, 10, 0, tzinfo=UTC),
    )
    fw_future_eval = FrameworkAssessmentRun(
        company_id=UUID(cid),
        template_id="non_financial_operating_company",
        template_revision="1.0.0",
        assessment_date=date(2026, 6, 1),
        catalogue_version="frameworks.v1",
        catalogue_revision="1.0.0",
        catalogue_snapshot_json={},
        not_applicable_criteria_json=[],
        summary_json={"total_evaluated": 0, "by_status": {}, "by_framework": {}},
        limitations_json=[],
        created_by="test",
        evaluated_at=datetime(2026, 6, 20, 10, 0, tzinfo=UTC),
        created_at=datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
    )
    db_session.add_all([fw_future_created, fw_future_eval])
    db_session.commit()

    r1 = client.post(
        f"/api/v1/reports/companies/{cid}/generate",
        json={"as_of_date": "2026-06-01", "security_id": sid},
    ).json()
    assert r1["data_coverage_json"]["investor_frameworks"] == "missing"
    assert r1["input_snapshot_json"]["framework_assessment_run_id"] is None

    # Eligible historical framework run -> selected
    fw_ok = FrameworkAssessmentRun(
        company_id=UUID(cid),
        template_id="non_financial_operating_company",
        template_revision="1.0.0",
        assessment_date=date(2026, 6, 1),
        catalogue_version="frameworks.v1",
        catalogue_revision="1.0.0",
        catalogue_snapshot_json={},
        not_applicable_criteria_json=[],
        summary_json={"total_evaluated": 0, "by_status": {}, "by_framework": {}},
        limitations_json=[],
        created_by="test",
        evaluated_at=datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
        created_at=datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
    )
    db_session.add(fw_ok)
    db_session.commit()

    r2 = client.post(
        f"/api/v1/reports/companies/{cid}/generate",
        json={"as_of_date": "2026-06-01", "security_id": sid},
    ).json()
    assert r2["data_coverage_json"]["investor_frameworks"] == "complete"
    assert r2["input_snapshot_json"]["framework_assessment_run_id"] == str(fw_ok.id)
    assert r2["input_snapshot_json"]["framework_assessment_run"]["evaluated_at"] is not None


def test_valuation_resolved_period_alignment(
    client: TestClient,
    db_session: Session,
) -> None:
    cid, sid, src, ret, norm = _seed_company_security_provenance(
        client, "Period Align Co", sector="Manufacturing", symbol="PACO", isin="INE004A01009"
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
        validate=False,
        calculate_ratios=False,
        items=[],
    )
    p2 = _add_period(
        client,
        cid,
        src,
        ret,
        norm,
        period_start="2025-04-01",
        period_end="2026-03-31",
        fiscal_year="FY2026",
        published_at="2026-05-15T10:00:00Z",
        validate=False,
        calculate_ratios=False,
        items=[],
    )

    # Start with NULL financial_period_id valuation and p1-linked valuation
    v_null = _make_val_run(
        cid,
        sid,
        method_id="pb",
        val_date=date(2026, 6, 1),
        published_at=datetime(2026, 5, 15, 10, 0, tzinfo=UTC),
        val=Decimal("1.5"),
        h="d" * 64,
        financial_period_id=None,
    )
    v_p1 = _make_val_run(
        cid,
        sid,
        method_id="pe",
        val_date=date(2025, 6, 1),
        published_at=datetime(2025, 5, 15, 10, 0, tzinfo=UTC),
        val=Decimal("12.0"),
        h="e" * 64,
        financial_period_id=p1,
    )
    db_session.add_all([v_null, v_p1])
    db_session.commit()

    # 1. Explicit p1 -> matches v_p1, excludes v_null
    rep_exp_p1 = client.post(
        f"/api/v1/reports/companies/{cid}/generate",
        json={"as_of_date": "2026-06-01", "security_id": sid, "financial_period_id": p1},
    ).json()
    assert rep_exp_p1["input_snapshot_json"]["valuation_run_ids"] == {"pe": str(v_p1.id)}
    assert any("NULL financial_period_id" in lim for lim in rep_exp_p1["limitations_json"])

    # 2. Explicit p2 -> mismatches v_p1 and excludes v_null -> missing
    rep_exp_p2 = client.post(
        f"/api/v1/reports/companies/{cid}/generate",
        json={"as_of_date": "2026-06-01", "security_id": sid, "financial_period_id": p2},
    ).json()
    assert rep_exp_p2["data_coverage_json"]["valuation"] == "missing"
    assert "valuation_financial_period_missing" in rep_exp_p2["missing_data_json"]
    assert "valuation_financial_period_mismatch" in rep_exp_p2["missing_data_json"]

    # 3. Auto-resolved (p2) with only v_p1 and v_null -> mismatch, v_p1 NOT selected
    rep_auto_miss = client.post(
        f"/api/v1/reports/companies/{cid}/generate",
        json={"as_of_date": "2026-06-01", "security_id": sid},
    ).json()
    assert rep_auto_miss["financial_period_id"] == p2
    assert rep_auto_miss["data_coverage_json"]["valuation"] == "missing"
    assert "valuation_financial_period_mismatch" in rep_auto_miss["missing_data_json"]

    # 4. Add p2-linked valuation (v_p2) -> auto-resolved p2 selects ONLY v_p2
    v_p2 = _make_val_run(
        cid,
        sid,
        method_id="pe",
        val_date=date(2026, 6, 1),
        published_at=datetime(2026, 5, 15, 10, 0, tzinfo=UTC),
        val=Decimal("15.0"),
        h="f" * 64,
        financial_period_id=p2,
    )
    db_session.add(v_p2)
    db_session.commit()

    rep_auto_ok = client.post(
        f"/api/v1/reports/companies/{cid}/generate",
        json={"as_of_date": "2026-06-01", "security_id": sid},
    ).json()
    assert rep_auto_ok["financial_period_id"] == p2
    assert rep_auto_ok["data_coverage_json"]["valuation"] == "complete"
    assert rep_auto_ok["input_snapshot_json"]["valuation_run_ids"] == {"pe": str(v_p2.id)}
    assert rep_auto_ok["input_snapshot_json"]["valuation_runs"]["pe"]["financial_period_id"] == p2
    assert "valuation_runs" not in rep_auto_ok["missing_data_json"]
    assert "valuation_financial_period_missing" in rep_auto_ok["missing_data_json"]
    assert "valuation_financial_period_mismatch" in rep_auto_ok["missing_data_json"]
    assert any("NULL financial_period_id" in lim for lim in rep_auto_ok["limitations_json"])
    assert any("different financial_period_id" in lim for lim in rep_auto_ok["limitations_json"])
