"""T22 End-to-End Pilot Research Validation tests for IREDA and Infosys."""

from __future__ import annotations

import io
from collections.abc import Generator
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import Base, create_db_engine, create_session_factory, get_db
from app.financials.models import FinancialLineItem, FinancialPeriod
from app.frameworks import service as fw_svc
from app.frameworks.schemas import FrameworkAssessmentRequest
from app.growth import service as growth_svc
from app.main import app
from app.market_data.models import MarketObservation
from app.ratios import service as ratio_svc
from app.reports import pdf as rep_pdf
from app.reports import service as rep_svc
from app.reports.schemas import ResearchReportGenerateRequest
from app.risks import service as risk_svc
from app.risks.schemas import RiskAssessmentRequest
from app.sector_templates import service as st_svc
from app.securities.models import Company, Security
from app.technicals import service as tech_svc
from app.technicals.schemas import TechnicalCalculateRequest
from app.valuations import service as val_svc
from app.valuations.schemas import ValuationCalculateRequest
from scripts.acquire_pilot_data import run_pilot_ingestion
from tests.test_pilot_acquisition import _create_raw_fixtures

AS_OF_PILOT = date(2026, 12, 8)


@pytest.fixture()
def pilot_e2e_db(tmp_path: Path) -> Generator[Session, None, None]:
    """Create an isolated SQLite DB populated with pilot ingestion fixtures."""
    db_path = tmp_path / "t22_pilot_e2e.db"
    engine = create_db_engine(f"sqlite:///{db_path.as_posix()}")
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)
    db = session_factory()
    raw_dir = tmp_path / "pilot_raw"
    _create_raw_fixtures(raw_dir)
    run_pilot_ingestion(db, raw_dir=raw_dir)
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def _q6(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def _q4(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def test_t22_sector_suitability_and_valuation_gating(pilot_e2e_db: Session) -> None:
    """Verify sector resolution, inapplicable vs missing separation, and valuation gating."""
    ireda = pilot_e2e_db.scalar(select(Company).where(Company.common_name == "IREDA"))
    infy = pilot_e2e_db.scalar(select(Company).where(Company.common_name == "Infosys"))
    assert ireda is not None and infy is not None

    ireda_sec = pilot_e2e_db.scalar(select(Security).where(Security.company_id == ireda.id))
    infy_sec = pilot_e2e_db.scalar(select(Security).where(Security.company_id == infy.id))
    assert ireda_sec is not None and infy_sec is not None

    latest_ireda_bar = pilot_e2e_db.scalar(
        select(MarketObservation.trading_date)
        .where(MarketObservation.security_id == ireda_sec.id)
        .order_by(MarketObservation.trading_date.desc())
    )
    latest_infy_bar = pilot_e2e_db.scalar(
        select(MarketObservation.trading_date)
        .where(MarketObservation.security_id == infy_sec.id)
        .order_by(MarketObservation.trading_date.desc())
    )
    assert latest_ireda_bar is not None and latest_infy_bar is not None

    # IREDA: lender_nbfc
    ireda_suit = st_svc.evaluate_company_suitability(
        pilot_e2e_db, ireda.id, as_of_date=latest_ireda_bar
    )
    assert ireda_suit.template_id == "lender_nbfc"
    assert [m.method_id for m in ireda_suit.supported_valuation_methods] == [
        "pb",
        "residual_income",
    ]
    assert {m.method_id for m in ireda_suit.unsuitable_valuation_methods} == {
        "fcff_dcf",
        "ev_ebitda",
    }
    inapplicable_ids = {m.metric_id for m in ireda_suit.inapplicable_metrics}
    assert {"gross_profit", "ebitda", "current_ratio", "roce"} <= inapplicable_ids
    assert "gross_npa" in ireda_suit.missing_required_inputs
    assert "capital_adequacy_ratio" in ireda_suit.missing_required_inputs

    # IREDA valuations: fcff_dcf unsuitable; pb & residual_income blocked by missing lender inputs
    ireda_dcf = val_svc.calculate_valuation(
        pilot_e2e_db,
        ireda.id,
        ValuationCalculateRequest(
            method_id="fcff_dcf",
            valuation_date=latest_ireda_bar,
            security_id=ireda_sec.id,
            created_by="t22_test",
        ),
    )
    assert ireda_dcf.status == "unsuitable"
    assert ireda_dcf.suitability_tier == "unsuitable"

    ireda_pb = val_svc.calculate_valuation(
        pilot_e2e_db,
        ireda.id,
        ValuationCalculateRequest(
            method_id="pb",
            valuation_date=latest_ireda_bar,
            security_id=ireda_sec.id,
            created_by="t22_test",
        ),
    )
    assert ireda_pb.status == "insufficient_data"
    assert set(ireda_pb.missing_inputs_json or []) >= {
        "balance_sheet.closing_diluted_shares",
        "balance_sheet.gross_npa",
        "balance_sheet.capital_adequacy_ratio",
    }

    # Infosys: non_financial_operating_company
    infy_suit = st_svc.evaluate_company_suitability(
        pilot_e2e_db, infy.id, as_of_date=latest_infy_bar
    )
    assert infy_suit.template_id == "non_financial_operating_company"
    assert {m.method_id for m in infy_suit.supported_valuation_methods} == {
        "fcff_dcf",
        "ev_ebitda",
        "pe",
    }
    assert "pb" in {m.method_id for m in infy_suit.restricted_valuation_methods}
    assert "gross_npa" in {m.metric_id for m in infy_suit.inapplicable_metrics}
    assert "total_debt" in infy_suit.missing_required_inputs

    # Infosys valuations: never infer total_debt from lease liabilities or invent closing shares
    infy_dcf = val_svc.calculate_valuation(
        pilot_e2e_db,
        infy.id,
        ValuationCalculateRequest(
            method_id="fcff_dcf",
            valuation_date=latest_infy_bar,
            security_id=infy_sec.id,
            created_by="t22_test",
        ),
    )
    assert infy_dcf.status == "insufficient_data"
    assert "balance_sheet.total_debt" in (infy_dcf.missing_inputs_json or [])

    infy_pe = val_svc.calculate_valuation(
        pilot_e2e_db,
        infy.id,
        ValuationCalculateRequest(
            method_id="pe",
            valuation_date=latest_infy_bar,
            security_id=infy_sec.id,
            created_by="t22_test",
        ),
    )
    assert infy_pe.status == "insufficient_data"
    assert "income_statement.weighted_average_diluted_shares" in (infy_pe.missing_inputs_json or [])


def test_t22_independent_decimal_reconciliation(pilot_e2e_db: Session) -> None:
    """Independently reconcile representative ratios, growth rates, and technical indicators."""
    ireda = pilot_e2e_db.scalar(select(Company).where(Company.common_name == "IREDA"))
    infy = pilot_e2e_db.scalar(select(Company).where(Company.common_name == "Infosys"))
    assert ireda is not None and infy is not None

    ireda_sec = pilot_e2e_db.scalar(select(Security).where(Security.company_id == ireda.id))
    infy_sec = pilot_e2e_db.scalar(select(Security).where(Security.company_id == infy.id))
    assert ireda_sec is not None and infy_sec is not None

    # 1. Ratios reconciliation
    ireda_ratios = ratio_svc.calculate_ratios_for_company(pilot_e2e_db, ireda.id)
    infy_ratios = ratio_svc.calculate_ratios_for_company(pilot_e2e_db, infy.id)

    ireda_calc = {
        r.ratio_id: Decimal(str(r.ratio_value))
        for r in ireda_ratios
        if r.status == "calculated" and r.ratio_id == "net_profit_margin"
    }
    assert ireda_calc["net_profit_margin"] == _q6(Decimal("1699") / Decimal("6742"))

    # Infosys FY2024-25 ratios reconciled against persisted line items (average denominators)
    infy_periods = list(
        pilot_e2e_db.scalars(
            select(FinancialPeriod)
            .where(FinancialPeriod.company_id == infy.id)
            .order_by(FinancialPeriod.period_end.asc())
        ).all()
    )
    assert len(infy_periods) == 2
    p24, p25 = infy_periods[0], infy_periods[1]
    li24 = {
        li.metric_key: Decimal(str(li.reported_value))
        for li in pilot_e2e_db.scalars(
            select(FinancialLineItem).where(FinancialLineItem.financial_period_id == p24.id)
        ).all()
    }
    li25 = {
        li.metric_key: Decimal(str(li.reported_value))
        for li in pilot_e2e_db.scalars(
            select(FinancialLineItem).where(FinancialLineItem.financial_period_id == p25.id)
        ).all()
    }
    fy25_ratios = {
        r.ratio_id: Decimal(str(r.ratio_value))
        for r in infy_ratios
        if r.status == "calculated" and r.financial_period_id == p25.id
    }
    avg_eq = (li24["total_equity"] + li25["total_equity"]) / Decimal("2")
    avg_assets = (li24["total_assets"] + li25["total_assets"]) / Decimal("2")
    avg_cap_emp = (
        (li24["total_assets"] - li24["current_liabilities"])
        + (li25["total_assets"] - li25["current_liabilities"])
    ) / Decimal("2")
    assert fy25_ratios["net_profit_margin"] == _q6(
        li25["profit_after_tax"] / li25["revenue_from_operations"]
    )
    assert fy25_ratios["operating_profit_margin"] == _q6(
        li25["ebit"] / li25["revenue_from_operations"]
    )
    assert fy25_ratios["roe"] == _q6(li25["profit_after_tax"] / avg_eq)
    assert fy25_ratios["roa"] == _q6(li25["profit_after_tax"] / avg_assets)
    assert fy25_ratios["roce"] == _q6(li25["ebit"] / avg_cap_emp)
    assert fy25_ratios["current_ratio"] == _q6(li25["current_assets"] / li25["current_liabilities"])
    assert fy25_ratios["cash_ratio"] == _q6(
        li25["cash_and_equivalents"] / li25["current_liabilities"]
    )
    assert fy25_ratios["asset_turnover"] == _q6(li25["revenue_from_operations"] / avg_assets)

    # 2. Growth reconciliation
    ireda_growths = {
        g.metric_id: Decimal(str(g.growth_pct))
        for g in growth_svc.calculate_growth_for_company(pilot_e2e_db, ireda.id)
        if g.status == "calculated"
    }
    assert ireda_growths["net_profit_growth"] == _q4(
        ((Decimal("1699") - Decimal("1252.23")) / Decimal("1252.23")) * Decimal("100")
    )
    assert ireda_growths["total_equity_growth"] == _q4(
        ((Decimal("10266") - Decimal("8559.43")) / Decimal("8559.43")) * Decimal("100")
    )

    infy_growths = {
        g.metric_id: Decimal(str(g.growth_pct))
        for g in growth_svc.calculate_growth_for_company(pilot_e2e_db, infy.id)
        if g.status == "calculated"
    }
    assert infy_growths["revenue_growth"] == _q4(
        ((Decimal("162990") - Decimal("153670")) / Decimal("153670")) * Decimal("100")
    )
    assert infy_growths["free_cash_flow_growth"] == _q4(
        ((Decimal("33457") - Decimal("23009")) / Decimal("23009")) * Decimal("100")
    )

    # 3. Technical indicators reconciliation on INFY fixture bars
    bars = list(
        pilot_e2e_db.scalars(
            select(MarketObservation)
            .where(
                MarketObservation.security_id == infy_sec.id,
                MarketObservation.adjustment_policy == "unadjusted",
            )
            .order_by(MarketObservation.trading_date.asc())
        ).all()
    )
    end_dt = bars[-1].trading_date
    techs = tech_svc.calculate_indicators(
        pilot_e2e_db,
        infy_sec.id,
        TechnicalCalculateRequest(
            start_date=bars[0].trading_date,
            end_date=end_dt,
            adjustment_policy="unadjusted",
        ),
    )
    latest_tech = {
        f"{t.indicator_id}:{t.parameter_key}": Decimal(str(t.value))
        for t in techs
        if t.trading_date == end_dt and t.value is not None
    }
    closes = [Decimal(str(b.close)) for b in bars]
    vols = [Decimal(str(b.volume)) for b in bars]
    if len(bars) >= 20:
        assert latest_tech["sma:period=20"] == _q6(sum(closes[-20:]) / Decimal("20"))
    if len(bars) >= 13:
        assert latest_tech["roc:period=12"] == _q6(
            ((closes[-1] - closes[-13]) / closes[-13]) * Decimal("100")
        )
    obv = vols[0]
    for i in range(1, len(closes)):
        if closes[i] > closes[i - 1]:
            obv += vols[i]
        elif closes[i] < closes[i - 1]:
            obv -= vols[i]
    assert latest_tech["obv:default"] == _q6(obv)


def test_t22_temporal_integrity_reports_pdf_and_reproducibility(pilot_e2e_db: Session) -> None:
    """Verify temporal cutoff, 8-section reports, PDF/API consistency, and reproducibility."""
    ireda = pilot_e2e_db.scalar(select(Company).where(Company.common_name == "IREDA"))
    infy = pilot_e2e_db.scalar(select(Company).where(Company.common_name == "Infosys"))
    assert ireda is not None and infy is not None

    ireda_sec = pilot_e2e_db.scalar(select(Security).where(Security.company_id == ireda.id))
    infy_sec = pilot_e2e_db.scalar(select(Security).where(Security.company_id == infy.id))
    assert ireda_sec is not None and infy_sec is not None

    # Populate upstream runs as of 2026-12-08 (and use fixture latest market date for reports)
    bars_infy = list(
        pilot_e2e_db.scalars(
            select(MarketObservation)
            .where(MarketObservation.security_id == infy_sec.id)
            .order_by(MarketObservation.trading_date.asc())
        ).all()
    )
    as_of_latest = max(AS_OF_PILOT, bars_infy[-1].trading_date)

    for comp, sec in ((ireda, ireda_sec), (infy, infy_sec)):
        ratio_svc.calculate_ratios_for_company(pilot_e2e_db, comp.id)
        growth_svc.calculate_growth_for_company(pilot_e2e_db, comp.id)
        risk_svc.assess_company_risks(
            pilot_e2e_db,
            comp.id,
            RiskAssessmentRequest(
                assessment_date=as_of_latest, security_id=sec.id, created_by="t22_test"
            ),
        )
        fw_svc.assess_company_frameworks(
            pilot_e2e_db,
            comp.id,
            FrameworkAssessmentRequest(
                assessment_date=as_of_latest, security_id=sec.id, created_by="t22_test"
            ),
        )

    # Temporal cutoff test: as_of_date = 2025-04-16
    # IREDA FY25 published 2025-04-15 (eligible); Infosys FY25 2025-04-17 (excluded -> FY24)
    hist_ireda = rep_svc.generate_research_report(
        pilot_e2e_db,
        ireda.id,
        ResearchReportGenerateRequest(
            as_of_date=date(2025, 4, 16), security_id=ireda_sec.id, created_by="t22_test"
        ),
    )
    hist_infy = rep_svc.generate_research_report(
        pilot_e2e_db,
        infy.id,
        ResearchReportGenerateRequest(
            as_of_date=date(2025, 4, 16), security_id=infy_sec.id, created_by="t22_test"
        ),
    )
    assert hist_ireda.input_snapshot_json["valuation_run_ids"] == {}
    assert hist_ireda.input_snapshot_json["risk_assessment_run_id"] is None
    assert hist_ireda.input_snapshot_json["framework_assessment_run_id"] is None
    # Infosys FY24 PAT=26248 appears, FY25 PAT=26750 does not leak into financial_analysis claims
    infy_hist_claims = " ".join(
        c["statement"]
        for s in hist_infy.sections
        if s.section_key == "financial_analysis"
        for c in (s.claims_json or [])
    )
    assert "26248" in infy_hist_claims
    assert "26750" not in infy_hist_claims

    # Full report + PDF + API parity + Reproducibility for Infosys
    r1 = rep_svc.generate_research_report(
        pilot_e2e_db,
        infy.id,
        ResearchReportGenerateRequest(
            as_of_date=as_of_latest, security_id=infy_sec.id, created_by="t22_test"
        ),
    )
    assert len(r1.sections) == 8
    orig_checksum = r1.content_checksum
    orig_hash = r1.reproducibility_hash

    # Same-config rerun -> exact_match
    r2 = rep_svc.generate_research_report(
        pilot_e2e_db,
        infy.id,
        ResearchReportGenerateRequest(
            as_of_date=as_of_latest, security_id=infy_sec.id, created_by="t22_test"
        ),
    )
    ver_same = rep_svc.verify_research_report(pilot_e2e_db, r1.id, compare_to_id=r2.id)
    assert ver_same["status"] == "exact_match"
    assert ver_same["manifest_valid"] is True
    assert ver_same["differences"] == []

    # Assumption scenario -> new run, original remains immutable
    r3 = rep_svc.generate_research_report(
        pilot_e2e_db,
        infy.id,
        ResearchReportGenerateRequest(
            as_of_date=as_of_latest,
            security_id=infy_sec.id,
            analyst_notes={"executive_summary": "Scenario: margin watch"},
            parent_run_id=r1.id,
            scenario_label="margin_watch",
            created_by="t22_test",
        ),
    )
    ver_scen = rep_svc.verify_research_report(pilot_e2e_db, r1.id, compare_to_id=r3.id)
    assert ver_scen["status"] == "assumptions_or_config_changed"
    pilot_e2e_db.refresh(r1)
    assert r1.content_checksum == orig_checksum
    assert r1.reproducibility_hash == orig_hash

    # PDF export and FastAPI endpoint consistency
    pdf_bytes = rep_pdf.render_research_report_pdf(r1)
    pdf_text = "\n".join(
        page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_bytes)).pages
    )
    assert "Infosys Limited" in pdf_text
    assert "[REPORTED FACT]" in pdf_text
    assert "[CALCULATED RESULT]" in pdf_text

    def _override_db() -> Generator[Session, None, None]:
        yield pilot_e2e_db

    app.dependency_overrides[get_db] = _override_db
    try:
        client = TestClient(app)
        resp_json = client.get(f"/api/v1/reports/{r1.id}")
        assert resp_json.status_code == 200
        body = resp_json.json()
        assert body["content_checksum"] == r1.content_checksum
        assert len(body["sections"]) == 8

        resp_pdf = client.get(f"/api/v1/reports/{r1.id}/pdf")
        assert resp_pdf.status_code == 200
        assert resp_pdf.headers["content-type"] == "application/pdf"
        assert resp_pdf.content[:4] == b"%PDF"
    finally:
        app.dependency_overrides.clear()
