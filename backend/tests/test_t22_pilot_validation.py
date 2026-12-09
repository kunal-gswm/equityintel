"""T22 End-to-End Pilot Research Validation against actual acquired pilot data."""

from __future__ import annotations

import hashlib
import io
import re
import shutil
from collections.abc import Generator
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.corporate_actions.models import CorporateAction
from app.db import Base, create_db_engine, create_session_factory, get_db
from app.financials.models import FinancialLineItem, FinancialPeriod
from app.frameworks import service as fw_svc
from app.frameworks.schemas import FrameworkAssessmentRequest
from app.growth import service as growth_svc
from app.main import app
from app.market_data.models import MarketObservation
from app.provenance.models import NormalizedRecord, RawPayload, SourceRetrieval
from app.ratios import service as ratio_svc
from app.reports import pdf as rep_pdf
from app.reports import reproducibility as rep_repro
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

ACTUAL_RAW_DIR = Path(__file__).resolve().parent / "fixtures" / "t22_actual_pilot"
TEJHQ_CACHE_DIR = ACTUAL_RAW_DIR / "tejhq"
VALIDATION_REPORT_PATH = (
    Path(__file__).resolve().parents[2] / "docs" / "validation" / "T22_END_TO_END_PILOT.md"
)
AS_OF_PILOT = date(2026, 12, 8)
EXPECTED_SECTION_ORDER = [
    "cover",
    "executive_summary",
    "financial_analysis",
    "technical_analysis",
    "valuation",
    "investor_frameworks",
    "risk_register",
    "limitations_and_methodology",
]
REQUIRED_RAW_FILES = [
    "infy_div_2024_05_31.htm",
    "infy_div_2024_10_29.htm",
    "infy_div_2025_05_30.htm",
    "infy_div_2025_10_27.htm",
    "infy_indas_fy25_exv99w03.htm",
    "ireda_pib_fy24.html",
    "ireda_pib_fy25.html",
    "tejhq_actions_INFY_page_0.json",
    "tejhq_actions_INFY_pages.json",
    "tejhq_actions_INFY.json",
    "tejhq_nse_INFY_pages.json",
    "tejhq_nse_INFY.json",
    "tejhq_nse_IREDA_pages.json",
    "tejhq_nse_IREDA.json",
]


@pytest.fixture()
def pilot_e2e_db(tmp_path: Path) -> Generator[Session, None, None]:
    """Create an isolated SQLite DB from tracked public filings + prepared TejHQ cache."""
    manifest_path = ACTUAL_RAW_DIR / "SHA256SUMS.txt"
    tejhq_manifest_path = ACTUAL_RAW_DIR / "TEJHQ_SHA256SUMS.txt"
    if (
        not ACTUAL_RAW_DIR.is_dir()
        or not manifest_path.is_file()
        or not tejhq_manifest_path.is_file()
    ):
        pytest.fail(f"Tracked T22 actual pilot fixtures or manifests missing: {ACTUAL_RAW_DIR}")
    if not TEJHQ_CACHE_DIR.is_dir():
        pytest.fail(
            "TejHQ dataset artifacts are not redistributed in Git due to upstream "
            "exchange-public-data terms. Run 'cd backend && uv run python -m "
            "scripts.prepare_t22_fixtures' to fetch and verify pinned SHA-256 checksums."
        )

    staged_raw = tmp_path / "pilot_raw"
    staged_raw.mkdir(parents=True, exist_ok=True)

    for line in manifest_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        expected_sha, fname = line.split(None, 1)
        artifact = ACTUAL_RAW_DIR / fname
        assert artifact.is_file(), f"Manifest artifact missing: {fname}"
        actual_sha = hashlib.sha256(artifact.read_bytes()).hexdigest()
        assert actual_sha == expected_sha, f"Checksum mismatch for {fname}"
        shutil.copy2(artifact, staged_raw / fname)

    for line in tejhq_manifest_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        expected_sha, fname = line.split(None, 1)
        artifact = TEJHQ_CACHE_DIR / fname
        if not artifact.is_file():
            pytest.fail(
                f"Prepared TejHQ artifact missing ({fname}). "
                "Run 'cd backend && uv run python -m scripts.prepare_t22_fixtures'."
            )
        actual_sha = hashlib.sha256(artifact.read_bytes()).hexdigest()
        assert actual_sha == expected_sha, f"Checksum mismatch for {fname}"
        shutil.copy2(artifact, staged_raw / fname)

    for derived_name in (
        "tejhq_nse_IREDA_pages.json",
        "tejhq_nse_IREDA.json",
        "tejhq_nse_INFY_pages.json",
        "tejhq_nse_INFY.json",
        "tejhq_actions_INFY_pages.json",
        "tejhq_actions_INFY.json",
    ):
        derived = TEJHQ_CACHE_DIR / derived_name
        if not derived.is_file():
            pytest.fail(
                f"Prepared TejHQ manifest/combined file missing ({derived_name}). "
                "Run 'cd backend && uv run python -m scripts.prepare_t22_fixtures'."
            )
        shutil.copy2(derived, staged_raw / derived_name)

    db_path = tmp_path / "t22_actual_pilot.db"
    engine = create_db_engine(f"sqlite:///{db_path.as_posix()}")
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)
    db = session_factory()
    run_pilot_ingestion(db, raw_dir=staged_raw)
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def _q6(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def _q4(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _line_items_map(db: Session, period_id: object) -> dict[str, Decimal]:
    return {
        li.metric_key: Decimal(str(li.reported_value))
        for li in db.scalars(
            select(FinancialLineItem).where(FinancialLineItem.financial_period_id == period_id)
        ).all()
    }


def test_t22_actual_pilot_fixture_and_provenance(pilot_e2e_db: Session) -> None:
    """Verify actual 729-bar market data, actual periods, dividends, and raw checksums."""
    ireda = pilot_e2e_db.scalar(select(Company).where(Company.common_name == "IREDA"))
    infy = pilot_e2e_db.scalar(select(Company).where(Company.common_name == "Infosys"))
    assert ireda is not None and infy is not None

    ireda_sec = pilot_e2e_db.scalar(select(Security).where(Security.company_id == ireda.id))
    infy_sec = pilot_e2e_db.scalar(select(Security).where(Security.company_id == infy.id))
    assert ireda_sec is not None and infy_sec is not None
    assert ireda_sec.isin == "INE202E01016" and ireda_sec.symbol == "IREDA"
    assert infy_sec.isin == "INE009A01021" and infy_sec.symbol == "INFY"

    # 729 EOD observations each, 2024-01-01 through 2026-12-08
    for sec in (ireda_sec, infy_sec):
        bars = list(
            pilot_e2e_db.scalars(
                select(MarketObservation)
                .where(
                    MarketObservation.security_id == sec.id,
                    MarketObservation.adjustment_policy == "unadjusted",
                )
                .order_by(MarketObservation.trading_date.asc())
            ).all()
        )
        assert len(bars) == 729
        assert bars[0].trading_date == date(2024, 1, 1)
        assert bars[-1].trading_date == date(2026, 12, 8)

    # Financial periods & publication timestamps
    ireda_periods = list(
        pilot_e2e_db.scalars(
            select(FinancialPeriod)
            .where(FinancialPeriod.company_id == ireda.id)
            .order_by(FinancialPeriod.period_end.asc())
        ).all()
    )
    assert [(p.fiscal_year, p.reporting_basis, p.period_end) for p in ireda_periods] == [
        ("2023-24", "standalone", date(2024, 3, 31)),
        ("2024-25", "standalone", date(2025, 3, 31)),
    ]
    assert ireda_periods[0].published_at == datetime(2024, 4, 20, 15, 24)
    assert ireda_periods[1].published_at == datetime(2025, 4, 15, 19, 53)

    infy_periods = list(
        pilot_e2e_db.scalars(
            select(FinancialPeriod)
            .where(FinancialPeriod.company_id == infy.id)
            .order_by(FinancialPeriod.period_end.asc())
        ).all()
    )
    assert [(p.fiscal_year, p.reporting_basis, p.period_end) for p in infy_periods] == [
        ("2023-24", "consolidated", date(2024, 3, 31)),
        ("2024-25", "consolidated", date(2025, 3, 31)),
    ]
    # Both FY25 and comparative FY24 come from 0001067491-25-000008/exv99w03.htm (filed 2025-04-17).
    # 12:00 UTC is a normalized date-only timestamp convention, not an observed SEC filing time.
    assert infy_periods[0].published_at == datetime(2025, 4, 17, 12, 0)
    assert infy_periods[1].published_at == datetime(2025, 4, 17, 12, 0)

    # Infosys: 4 verified dividend records + special-dividend uniqueness limitation documented
    divs = list(
        pilot_e2e_db.scalars(
            select(CorporateAction)
            .where(CorporateAction.security_id == infy_sec.id)
            .order_by(CorporateAction.ex_date.asc())
        ).all()
    )
    assert len(divs) == 4
    assert all(d.verification_status == "verified" for d in divs)
    assert [(d.ex_date, d.record_date, Decimal(str(d.cash_amount))) for d in divs] == [
        (date(2024, 5, 31), date(2024, 5, 31), Decimal("20.00")),
        (date(2024, 10, 29), date(2024, 10, 29), Decimal("21.00")),
        (date(2025, 5, 30), date(2025, 5, 30), Decimal("22.00")),
        (date(2025, 10, 27), date(2025, 10, 27), Decimal("23.00")),
    ]
    assert "special" in (divs[0].notes or "").lower()

    # Per-artifact provenance & SHA-256 verification (no global hash-bag matching)
    def _raw_for_retrieval(retrieval_id: object) -> tuple[SourceRetrieval, RawPayload]:
        ret = pilot_e2e_db.get(SourceRetrieval, retrieval_id)
        assert ret is not None
        rp = pilot_e2e_db.scalar(select(RawPayload).where(RawPayload.retrieval_id == ret.id))
        assert rp is not None
        return ret, rp

    # Financial filings linked to exact company periods & filing_reference URLs
    assert "PRID=2018321" in (ireda_periods[0].filing_reference or "")
    ir_fy24_ret, ir_fy24_rp = _raw_for_retrieval(ireda_periods[0].retrieval_id)
    ir_fy24_sha = hashlib.sha256(
        (ACTUAL_RAW_DIR / "ireda_pib_fy24.html").read_text(encoding="utf-8").encode("utf-8")
    ).hexdigest()
    assert ir_fy24_ret.payload_checksum == ir_fy24_rp.payload_checksum == ir_fy24_sha

    assert "PRID=2121943" in (ireda_periods[1].filing_reference or "")
    ir_fy25_ret, ir_fy25_rp = _raw_for_retrieval(ireda_periods[1].retrieval_id)
    ir_fy25_sha = hashlib.sha256(
        (ACTUAL_RAW_DIR / "ireda_pib_fy25.html").read_text(encoding="utf-8").encode("utf-8")
    ).hexdigest()
    assert ir_fy25_ret.payload_checksum == ir_fy25_rp.payload_checksum == ir_fy25_sha

    infy_fy_sha = hashlib.sha256(
        (ACTUAL_RAW_DIR / "infy_indas_fy25_exv99w03.htm").read_bytes()
    ).hexdigest()
    for p in infy_periods:
        assert "000106749125000008/exv99w03.htm" in (p.filing_reference or "")
        ret, rp = _raw_for_retrieval(p.retrieval_id)
        assert ret.payload_checksum == rp.payload_checksum == infy_fy_sha

    # Dividend filings linked to exact CorporateAction records
    div_files = {
        date(2024, 5, 31): "infy_div_2024_05_31.htm",
        date(2024, 10, 29): "infy_div_2024_10_29.htm",
        date(2025, 5, 30): "infy_div_2025_05_30.htm",
        date(2025, 10, 27): "infy_div_2025_10_27.htm",
    }
    for d in divs:
        ret, rp = _raw_for_retrieval(d.retrieval_id)
        assert ret.security_id == infy_sec.id
        div_sha = hashlib.sha256((ACTUAL_RAW_DIR / div_files[d.ex_date]).read_bytes()).hexdigest()
        assert ret.payload_checksum == rp.payload_checksum == div_sha

    # Actions-feed page provenance
    actions_recs = list(
        pilot_e2e_db.scalars(
            select(NormalizedRecord).where(
                NormalizedRecord.record_domain == "corporate_action_exchange_feed_page"
            )
        ).all()
    )
    assert len(actions_recs) == 1
    act_ret, act_rp = _raw_for_retrieval(actions_recs[0].retrieval_id)
    assert "'INFY'" in (actions_recs[0].normalized_data_json.get("where") or "")
    assert "config=actions" in (actions_recs[0].normalized_data_json.get("source_url") or "")
    act_sha = hashlib.sha256(
        (TEJHQ_CACHE_DIR / "tejhq_actions_INFY_page_0.json").read_bytes()
    ).hexdigest()
    assert act_ret.payload_checksum == act_rp.payload_checksum == act_sha

    # Every market response page (8 IREDA + 8 INFY) linked to exact RawPayload and offset
    market_page_recs = list(
        pilot_e2e_db.scalars(
            select(NormalizedRecord).where(NormalizedRecord.record_domain == "market_data_api_page")
        ).all()
    )
    assert len(market_page_recs) == 16
    for sym in ("IREDA", "INFY"):
        sec_pages = [
            r for r in market_page_recs if f"'{sym}'" in (r.normalized_data_json.get("where") or "")
        ]
        assert len(sec_pages) == 8
        sec_pages.sort(key=lambda r: int(r.normalized_data_json["offset"]))
        assert [int(r.normalized_data_json["offset"]) for r in sec_pages] == list(
            range(0, 800, 100)
        )
        assert [int(r.normalized_data_json["returned_rows"]) for r in sec_pages] == [100] * 7 + [29]
        assert sum(int(r.normalized_data_json["returned_rows"]) for r in sec_pages) == 729
        for rec in sec_pages:
            off = int(rec.normalized_data_json["offset"])
            assert int(rec.normalized_data_json["num_rows_total"]) == 729
            ret, rp = _raw_for_retrieval(rec.retrieval_id)
            assert f"offset={off}" in (rec.normalized_data_json.get("source_url") or "")
            page_sha = hashlib.sha256(
                (TEJHQ_CACHE_DIR / f"tejhq_nse_{sym}_page_{off}.json").read_bytes()
            ).hexdigest()
            assert ret.payload_checksum == rp.payload_checksum == page_sha
            assert rec.normalized_data_json["sha256"] == page_sha


def test_t22_sector_suitability_valuations_risks_and_frameworks(pilot_e2e_db: Session) -> None:
    """Verify T14 suitability, T15 valuation gating, T16 risks, and T17 frameworks."""
    ireda = pilot_e2e_db.scalar(select(Company).where(Company.common_name == "IREDA"))
    infy = pilot_e2e_db.scalar(select(Company).where(Company.common_name == "Infosys"))
    assert ireda is not None and infy is not None

    ireda_sec = pilot_e2e_db.scalar(select(Security).where(Security.company_id == ireda.id))
    infy_sec = pilot_e2e_db.scalar(select(Security).where(Security.company_id == infy.id))
    assert ireda_sec is not None and infy_sec is not None

    # Populate T11 & T12 so T16/T17 have all available inputs
    ratio_svc.calculate_ratios_for_company(pilot_e2e_db, ireda.id)
    ratio_svc.calculate_ratios_for_company(pilot_e2e_db, infy.id)
    growth_svc.calculate_growth_for_company(pilot_e2e_db, ireda.id)
    growth_svc.calculate_growth_for_company(pilot_e2e_db, infy.id)

    # T14 IREDA
    ireda_suit = st_svc.evaluate_company_suitability(pilot_e2e_db, ireda.id, as_of_date=AS_OF_PILOT)
    assert ireda_suit.template_id == "lender_nbfc"
    assert ireda_suit.template_revision == "1.0.0"
    assert [m.method_id for m in ireda_suit.supported_valuation_methods] == [
        "pb",
        "residual_income",
    ]
    assert [m.method_id for m in ireda_suit.restricted_valuation_methods] == ["ddm", "pe"]
    assert {m.method_id for m in ireda_suit.unsuitable_valuation_methods} == {
        "fcff_dcf",
        "ev_ebitda",
    }
    assert {"gross_profit", "ebitda", "current_ratio", "roce"} <= {
        m.metric_id for m in ireda_suit.inapplicable_metrics
    }
    assert set(ireda_suit.missing_required_inputs) >= {
        "gross_npa",
        "net_npa",
        "capital_adequacy_ratio",
        "total_assets",
    }

    # T15 IREDA valuations (all blocked/unsuitable as expected)
    ireda_dcf = val_svc.calculate_valuation(
        pilot_e2e_db,
        ireda.id,
        ValuationCalculateRequest(
            method_id="fcff_dcf", valuation_date=AS_OF_PILOT, security_id=ireda_sec.id
        ),
    )
    assert ireda_dcf.status == "unsuitable" and ireda_dcf.suitability_tier == "unsuitable"

    ireda_pb = val_svc.calculate_valuation(
        pilot_e2e_db,
        ireda.id,
        ValuationCalculateRequest(
            method_id="pb", valuation_date=AS_OF_PILOT, security_id=ireda_sec.id
        ),
    )
    assert ireda_pb.status == "insufficient_data" and ireda_pb.suitability_tier == "primary"
    assert ireda_pb.missing_inputs_json == [
        "balance_sheet.closing_diluted_shares",
        "balance_sheet.gross_npa",
        "balance_sheet.net_npa",
        "balance_sheet.capital_adequacy_ratio",
    ]

    ireda_ri = val_svc.calculate_valuation(
        pilot_e2e_db,
        ireda.id,
        ValuationCalculateRequest(
            method_id="residual_income", valuation_date=AS_OF_PILOT, security_id=ireda_sec.id
        ),
    )
    assert ireda_ri.status == "insufficient_data" and ireda_ri.suitability_tier == "eligible"
    assert ireda_ri.missing_inputs_json == [
        "balance_sheet.gross_npa",
        "balance_sheet.net_npa",
        "balance_sheet.capital_adequacy_ratio",
    ]

    ireda_pe = val_svc.calculate_valuation(
        pilot_e2e_db,
        ireda.id,
        ValuationCalculateRequest(
            method_id="pe", valuation_date=AS_OF_PILOT, security_id=ireda_sec.id
        ),
    )
    assert ireda_pe.status == "insufficient_data" and ireda_pe.suitability_tier == "secondary"
    assert ireda_pe.missing_inputs_json == ["income_statement.weighted_average_diluted_shares"]

    # T14 Infosys
    infy_suit = st_svc.evaluate_company_suitability(pilot_e2e_db, infy.id, as_of_date=AS_OF_PILOT)
    assert infy_suit.template_id == "non_financial_operating_company"
    assert infy_suit.template_revision == "1.0.0"
    assert {m.method_id for m in infy_suit.supported_valuation_methods} == {
        "fcff_dcf",
        "ev_ebitda",
        "pe",
    }
    assert {m.method_id for m in infy_suit.restricted_valuation_methods} == {
        "pb",
        "ddm",
        "residual_income",
    }
    assert infy_suit.unsuitable_valuation_methods == []
    assert {"gross_npa", "net_npa", "capital_adequacy_ratio"} <= {
        m.metric_id for m in infy_suit.inapplicable_metrics
    }
    assert "total_debt" in infy_suit.missing_required_inputs

    # T15 Infosys valuations (no debt inference from leases, no fabricated shares)
    infy_dcf = val_svc.calculate_valuation(
        pilot_e2e_db,
        infy.id,
        ValuationCalculateRequest(
            method_id="fcff_dcf", valuation_date=AS_OF_PILOT, security_id=infy_sec.id
        ),
    )
    assert infy_dcf.status == "insufficient_data"
    assert infy_dcf.missing_inputs_json == ["balance_sheet.total_debt"]

    infy_pe = val_svc.calculate_valuation(
        pilot_e2e_db,
        infy.id,
        ValuationCalculateRequest(
            method_id="pe", valuation_date=AS_OF_PILOT, security_id=infy_sec.id
        ),
    )
    assert infy_pe.status == "insufficient_data"
    assert infy_pe.missing_inputs_json == ["income_statement.weighted_average_diluted_shares"]

    infy_pb = val_svc.calculate_valuation(
        pilot_e2e_db,
        infy.id,
        ValuationCalculateRequest(
            method_id="pb", valuation_date=AS_OF_PILOT, security_id=infy_sec.id
        ),
    )
    assert infy_pb.status == "insufficient_data" and infy_pb.suitability_tier == "secondary"
    assert infy_pb.missing_inputs_json == ["balance_sheet.closing_diluted_shares"]

    # T16 Risks
    ireda_risks = {
        e.rule_id: e.assessment_status
        for e in risk_svc.assess_company_risks(
            pilot_e2e_db,
            ireda.id,
            RiskAssessmentRequest(assessment_date=AS_OF_PILOT, security_id=ireda_sec.id),
        ).entries
    }
    assert len(ireda_risks) == 14
    assert ireda_risks["RISK_GOV_DISCLOSURE_AND_QUALITY"] == "assessed"
    assert ireda_risks["RISK_MKT_DRAWDOWN_AND_VOLATILITY"] == "assessed"
    assert ireda_risks["RISK_CRD_ASSET_QUALITY_NPA"] == "missing_evidence"
    assert ireda_risks["RISK_FIN_HIGH_LEVERAGE"] == "not_applicable"

    infy_risks = {
        e.rule_id: e.assessment_status
        for e in risk_svc.assess_company_risks(
            pilot_e2e_db,
            infy.id,
            RiskAssessmentRequest(assessment_date=AS_OF_PILOT, security_id=infy_sec.id),
        ).entries
    }
    assert len(infy_risks) == 14
    assert infy_risks["RISK_BUS_MARGIN_COMPRESSION"] == "assessed"
    assert infy_risks["RISK_FIN_CASH_FLOW_WEAKNESS"] == "assessed"
    assert infy_risks["RISK_FIN_HIGH_LEVERAGE"] == "missing_evidence"
    assert infy_risks["RISK_CRD_ASSET_QUALITY_NPA"] == "not_applicable"

    # T17 Frameworks
    ireda_fw = {
        r.criterion_id: r.status
        for r in fw_svc.assess_company_frameworks(
            pilot_e2e_db,
            ireda.id,
            FrameworkAssessmentRequest(assessment_date=AS_OF_PILOT, security_id=ireda_sec.id),
        ).results
    }
    assert len(ireda_fw) == 13
    assert ireda_fw["BUF_PROFITABILITY_CONSISTENCY"] == "pass"
    assert ireda_fw["BUF_ROE_AND_CAPITAL_EFFICIENCY"] == "pass"
    assert ireda_fw["GRH_EARNINGS_CONSISTENCY"] == "pass"
    assert ireda_fw["DIM_CREDIT_AND_CAPITAL_FORTRESS"] == "insufficient"

    infy_fw = {
        r.criterion_id: r.status
        for r in fw_svc.assess_company_frameworks(
            pilot_e2e_db,
            infy.id,
            FrameworkAssessmentRequest(assessment_date=AS_OF_PILOT, security_id=infy_sec.id),
        ).results
    }
    assert len(infy_fw) == 17
    assert infy_fw["BUF_OCF_AND_EARNINGS_QUALITY"] == "pass"
    assert infy_fw["DIM_LIQUIDITY_AND_FUNDING"] == "pass"
    assert infy_fw["BUF_RESILIENCE_AND_GROWTH"] == "concern"
    assert infy_fw["LYN_REVENUE_AND_EARNINGS_GROWTH"] == "fail"


def test_t22_independent_decimal_reconciliation(pilot_e2e_db: Session) -> None:
    """Independently reconcile all reported ratios, growth rates, and technicals."""
    ireda = pilot_e2e_db.scalar(select(Company).where(Company.common_name == "IREDA"))
    infy = pilot_e2e_db.scalar(select(Company).where(Company.common_name == "Infosys"))
    assert ireda is not None and infy is not None

    ireda_sec = pilot_e2e_db.scalar(select(Security).where(Security.company_id == ireda.id))
    infy_sec = pilot_e2e_db.scalar(select(Security).where(Security.company_id == infy.id))
    assert ireda_sec is not None and infy_sec is not None

    # 1. Ratios reconciliation from persisted source line items
    ireda_periods = list(
        pilot_e2e_db.scalars(
            select(FinancialPeriod)
            .where(FinancialPeriod.company_id == ireda.id)
            .order_by(FinancialPeriod.period_end.asc())
        ).all()
    )
    ir24, ir25 = (
        _line_items_map(pilot_e2e_db, ireda_periods[0].id),
        _line_items_map(pilot_e2e_db, ireda_periods[1].id),
    )
    ireda_ratios = ratio_svc.calculate_ratios_for_company(pilot_e2e_db, ireda.id)
    ir24_r = {
        r.ratio_id: Decimal(str(r.ratio_value))
        for r in ireda_ratios
        if r.status == "calculated" and r.financial_period_id == ireda_periods[0].id
    }
    ir25_r = {
        r.ratio_id: Decimal(str(r.ratio_value))
        for r in ireda_ratios
        if r.status == "calculated" and r.financial_period_id == ireda_periods[1].id
    }
    assert ir24_r["roe"] == _q6(ir24["profit_after_tax"] / ir24["total_equity"])
    assert ir25_r["roe"] == _q6(
        ir25["profit_after_tax"] / ((ir24["total_equity"] + ir25["total_equity"]) / Decimal("2"))
    )
    assert ir25_r["net_profit_margin"] == _q6(
        ir25["profit_after_tax"] / ir25["revenue_from_operations"]
    )

    infy_periods = list(
        pilot_e2e_db.scalars(
            select(FinancialPeriod)
            .where(FinancialPeriod.company_id == infy.id)
            .order_by(FinancialPeriod.period_end.asc())
        ).all()
    )
    in24, in25 = (
        _line_items_map(pilot_e2e_db, infy_periods[0].id),
        _line_items_map(pilot_e2e_db, infy_periods[1].id),
    )
    infy_ratios = ratio_svc.calculate_ratios_for_company(pilot_e2e_db, infy.id)
    in25_r = {
        r.ratio_id: Decimal(str(r.ratio_value))
        for r in infy_ratios
        if r.status == "calculated" and r.financial_period_id == infy_periods[1].id
    }
    avg_eq = (in24["total_equity"] + in25["total_equity"]) / Decimal("2")
    avg_assets = (in24["total_assets"] + in25["total_assets"]) / Decimal("2")
    avg_cap_emp = (
        (in24["total_assets"] - in24["current_liabilities"])
        + (in25["total_assets"] - in25["current_liabilities"])
    ) / Decimal("2")
    assert in25_r["net_profit_margin"] == _q6(
        in25["profit_after_tax"] / in25["revenue_from_operations"]
    )
    assert in25_r["operating_profit_margin"] == _q6(in25["ebit"] / in25["revenue_from_operations"])
    assert in25_r["roe"] == _q6(in25["profit_after_tax"] / avg_eq)
    assert in25_r["roa"] == _q6(in25["profit_after_tax"] / avg_assets)
    assert in25_r["roce"] == _q6(in25["ebit"] / avg_cap_emp)
    assert in25_r["current_ratio"] == _q6(in25["current_assets"] / in25["current_liabilities"])
    assert in25_r["cash_ratio"] == _q6(in25["cash_and_equivalents"] / in25["current_liabilities"])
    assert in25_r["asset_turnover"] == _q6(in25["revenue_from_operations"] / avg_assets)

    # 2. Growth reconciliation
    ireda_g = {
        g.metric_id: Decimal(str(g.growth_pct))
        for g in growth_svc.calculate_growth_for_company(pilot_e2e_db, ireda.id)
        if g.status == "calculated"
    }
    assert ireda_g["net_profit_growth"] == _q4(
        ((ir25["profit_after_tax"] - ir24["profit_after_tax"]) / ir24["profit_after_tax"])
        * Decimal("100")
    )
    assert ireda_g["total_equity_growth"] == _q4(
        ((ir25["total_equity"] - ir24["total_equity"]) / ir24["total_equity"]) * Decimal("100")
    )

    infy_g = {
        g.metric_id: Decimal(str(g.growth_pct))
        for g in growth_svc.calculate_growth_for_company(pilot_e2e_db, infy.id)
        if g.status == "calculated"
    }
    fcf24 = in24["operating_cash_flow"] - in24["capital_expenditure"]
    fcf25 = in25["operating_cash_flow"] - in25["capital_expenditure"]
    assert infy_g["revenue_growth"] == _q4(
        (
            (in25["revenue_from_operations"] - in24["revenue_from_operations"])
            / in24["revenue_from_operations"]
        )
        * Decimal("100")
    )
    assert infy_g["operating_profit_growth"] == _q4(
        ((in25["ebit"] - in24["ebit"]) / in24["ebit"]) * Decimal("100")
    )
    assert infy_g["net_profit_growth"] == _q4(
        ((in25["profit_after_tax"] - in24["profit_after_tax"]) / in24["profit_after_tax"])
        * Decimal("100")
    )
    assert infy_g["total_assets_growth"] == _q4(
        ((in25["total_assets"] - in24["total_assets"]) / in24["total_assets"]) * Decimal("100")
    )
    assert infy_g["total_equity_growth"] == _q4(
        ((in25["total_equity"] - in24["total_equity"]) / in24["total_equity"]) * Decimal("100")
    )
    assert infy_g["operating_cash_flow_growth"] == _q4(
        ((in25["operating_cash_flow"] - in24["operating_cash_flow"]) / in24["operating_cash_flow"])
        * Decimal("100")
    )
    assert infy_g["free_cash_flow_growth"] == _q4(((fcf25 - fcf24) / fcf24) * Decimal("100"))

    # 3. Technical indicators reconciliation on full 729-bar series for BOTH companies
    for sec in (ireda_sec, infy_sec):
        bars = list(
            pilot_e2e_db.scalars(
                select(MarketObservation)
                .where(
                    MarketObservation.security_id == sec.id,
                    MarketObservation.adjustment_policy == "unadjusted",
                )
                .order_by(MarketObservation.trading_date.asc())
            ).all()
        )
        assert len(bars) == 729
        techs = tech_svc.calculate_indicators(
            pilot_e2e_db,
            sec.id,
            TechnicalCalculateRequest(
                start_date=date(2024, 1, 1),
                end_date=AS_OF_PILOT,
                adjustment_policy="unadjusted",
            ),
        )
        latest = {
            f"{t.indicator_id}:{t.parameter_key}": Decimal(str(t.value))
            for t in techs
            if t.trading_date == AS_OF_PILOT and t.value is not None
        }
        closes = [Decimal(str(b.close)) for b in bars]
        vols = [Decimal(str(b.volume)) for b in bars]
        assert latest["sma:period=20"] == _q6(sum(closes[-20:]) / Decimal("20"))
        assert latest["sma:period=50"] == _q6(sum(closes[-50:]) / Decimal("50"))
        assert latest["roc:period=12"] == _q6(
            ((closes[-1] - closes[-13]) / closes[-13]) * Decimal("100")
        )
        obv = vols[0]
        for i in range(1, len(closes)):
            if closes[i] > closes[i - 1]:
                obv += vols[i]
            elif closes[i] < closes[i - 1]:
                obv -= vols[i]
        assert latest["obv:default"] == _q6(obv)


def test_t22_temporal_integrity_reports_pdf_and_reproducibility(pilot_e2e_db: Session) -> None:
    """Verify temporal integrity, 8-section reports, PDF/API parity, and T21 reproducibility."""
    ireda = pilot_e2e_db.scalar(select(Company).where(Company.common_name == "IREDA"))
    infy = pilot_e2e_db.scalar(select(Company).where(Company.common_name == "Infosys"))
    assert ireda is not None and infy is not None

    ireda_sec = pilot_e2e_db.scalar(select(Security).where(Security.company_id == ireda.id))
    infy_sec = pilot_e2e_db.scalar(select(Security).where(Security.company_id == infy.id))
    assert ireda_sec is not None and infy_sec is not None

    for comp, sec in ((ireda, ireda_sec), (infy, infy_sec)):
        ratio_svc.calculate_ratios_for_company(pilot_e2e_db, comp.id)
        growth_svc.calculate_growth_for_company(pilot_e2e_db, comp.id)
        tech_svc.calculate_indicators(
            pilot_e2e_db,
            sec.id,
            TechnicalCalculateRequest(
                start_date=date(2024, 1, 1), end_date=AS_OF_PILOT, adjustment_policy="unadjusted"
            ),
        )
        risk_svc.assess_company_risks(
            pilot_e2e_db,
            comp.id,
            RiskAssessmentRequest(assessment_date=AS_OF_PILOT, security_id=sec.id),
        )
        fw_svc.assess_company_frameworks(
            pilot_e2e_db,
            comp.id,
            FrameworkAssessmentRequest(assessment_date=AS_OF_PILOT, security_id=sec.id),
        )

    # Temporal cutoff at 2025-04-16
    cutoff = date(2025, 4, 16)
    hist_ireda = rep_svc.generate_research_report(
        pilot_e2e_db,
        ireda.id,
        ResearchReportGenerateRequest(as_of_date=cutoff, security_id=ireda_sec.id),
    )
    hist_infy = rep_svc.generate_research_report(
        pilot_e2e_db,
        infy.id,
        ResearchReportGenerateRequest(as_of_date=cutoff, security_id=infy_sec.id),
    )
    for hr in (hist_ireda, hist_infy):
        assert hr.input_snapshot_json["valuation_run_ids"] == {}
        assert hr.input_snapshot_json["risk_assessment_run_id"] is None
        assert hr.input_snapshot_json["framework_assessment_run_id"] is None
        latest_obs_str = hr.input_snapshot_json.get("latest_market_observation_date")
        if latest_obs_str:
            assert date.fromisoformat(latest_obs_str) <= cutoff

    ir_fy25 = pilot_e2e_db.scalar(
        select(FinancialPeriod).where(
            FinancialPeriod.company_id == ireda.id, FinancialPeriod.fiscal_year == "2024-25"
        )
    )
    in_fy25 = pilot_e2e_db.scalar(
        select(FinancialPeriod).where(
            FinancialPeriod.company_id == infy.id, FinancialPeriod.fiscal_year == "2024-25"
        )
    )
    assert ir_fy25 is not None and in_fy25 is not None
    assert hist_ireda.input_snapshot_json["financial_period_id"] == str(ir_fy25.id)
    # Both Infosys periods were published in 2025-04-17 FY25 filing -> excluded at 2025-04-16
    assert hist_infy.input_snapshot_json["financial_period_id"] is None

    hist_infy_apr18 = rep_svc.generate_research_report(
        pilot_e2e_db,
        infy.id,
        ResearchReportGenerateRequest(as_of_date=date(2025, 4, 18), security_id=infy_sec.id),
    )
    assert hist_infy_apr18.input_snapshot_json["financial_period_id"] == str(in_fy25.id)

    # Both companies: full report, PDF/API parity, and T21 reproducibility
    def _override_db() -> Generator[Session, None, None]:
        yield pilot_e2e_db

    app.dependency_overrides[get_db] = _override_db
    try:
        client = TestClient(app)
        expected_pdf_tokens = {
            "IREDA": [
                "Indian Renewable Energy Development Agency Limited",
                "1699",
                "6742",
                "crores",
            ],
            "Infosys": ["Infosys Limited", "162990", "26750", "95818", "crores"],
        }
        for comp, sec in ((ireda, ireda_sec), (infy, infy_sec)):
            r1 = rep_svc.generate_research_report(
                pilot_e2e_db,
                comp.id,
                ResearchReportGenerateRequest(as_of_date=AS_OF_PILOT, security_id=sec.id),
            )
            assert [s.section_key for s in r1.sections] == EXPECTED_SECTION_ORDER
            orig_checksum = r1.content_checksum
            orig_hash = r1.reproducibility_hash
            orig_section_count = len(r1.sections)

            # Recompute and verify checksum & hash independently
            assert rep_repro.compute_report_content_checksum(r1) == orig_checksum
            assert (
                rep_repro.compute_reproducibility_hash(r1.reproducibility_manifest_json)
                == orig_hash
            )

            # Same-config rerun -> exact_match
            r2 = rep_svc.generate_research_report(
                pilot_e2e_db,
                comp.id,
                ResearchReportGenerateRequest(as_of_date=AS_OF_PILOT, security_id=sec.id),
            )
            ver_same = rep_svc.verify_research_report(pilot_e2e_db, r1.id, compare_to_id=r2.id)
            assert ver_same["status"] == "exact_match"
            assert ver_same["manifest_valid"] is True
            assert ver_same["differences"] == []

            # Scenario run -> assumptions_or_config_changed; original remains immutable
            r3 = rep_svc.generate_research_report(
                pilot_e2e_db,
                comp.id,
                ResearchReportGenerateRequest(
                    as_of_date=AS_OF_PILOT,
                    security_id=sec.id,
                    analyst_notes={"executive_summary": "Scenario: conservative margin watch"},
                    parent_run_id=r1.id,
                    scenario_label="conservative_notes",
                ),
            )
            ver_scen = rep_svc.verify_research_report(pilot_e2e_db, r1.id, compare_to_id=r3.id)
            assert ver_scen["status"] == "assumptions_or_config_changed"
            pilot_e2e_db.refresh(r1)
            assert r1.content_checksum == orig_checksum
            assert r1.reproducibility_hash == orig_hash
            assert len(r1.sections) == orig_section_count

            # JSON API & PDF API parity
            resp_json = client.get(f"/api/v1/reports/{r1.id}")
            assert resp_json.status_code == 200
            body = resp_json.json()
            assert body["content_checksum"] == orig_checksum
            assert [s["section_key"] for s in body["sections"]] == EXPECTED_SECTION_ORDER
            fin_claims = [
                c
                for s in body["sections"]
                if s["section_key"] == "financial_analysis"
                for c in s["claims_json"]
            ]
            assert any(
                c["claim_type"] == "reported_fact" and c.get("source_ref") for c in fin_claims
            )
            assert any(
                c["claim_type"] == "calculated_result" and c.get("source_ref") for c in fin_claims
            )

            resp_pdf = client.get(f"/api/v1/reports/{r1.id}/pdf")
            assert resp_pdf.status_code == 200
            assert resp_pdf.headers["content-type"] == "application/pdf"
            assert resp_pdf.content == rep_pdf.render_research_report_pdf(r1)
            pdf_text = "\n".join(
                page.extract_text() or "" for page in PdfReader(io.BytesIO(resp_pdf.content)).pages
            )
            for token in expected_pdf_tokens[comp.common_name]:
                assert token in pdf_text
            assert "2025-03-31" in pdf_text
            assert "[REPORTED FACT]" in pdf_text
            assert "[CALCULATED RESULT]" in pdf_text
    finally:
        app.dependency_overrides.clear()


def test_t22_validation_report_checksums_match_manifests() -> None:
    """Every 64-hex SHA-256 documented in T22_END_TO_END_PILOT.md must match manifests."""
    report_text = VALIDATION_REPORT_PATH.read_text(encoding="utf-8")
    allowed_hashes: set[str] = set()
    for manifest in (ACTUAL_RAW_DIR / "SHA256SUMS.txt", ACTUAL_RAW_DIR / "TEJHQ_SHA256SUMS.txt"):
        for line in manifest.read_text(encoding="utf-8").splitlines():
            if line.strip():
                sha, _ = line.split(None, 1)
                allowed_hashes.add(sha)
    # Include UTF-8 normalized RawPayload checksums for IREDA PIB HTML releases
    for html_name in ("ireda_pib_fy24.html", "ireda_pib_fy25.html"):
        allowed_hashes.add(
            hashlib.sha256(
                (ACTUAL_RAW_DIR / html_name).read_text(encoding="utf-8").encode("utf-8")
            ).hexdigest()
        )
    doc_hashes = set(re.findall(r"\b[0-9a-f]{64}\b", report_text))
    assert len(doc_hashes) >= 10
    unknown = doc_hashes - allowed_hashes
    assert not unknown, f"Report contains checksums not matching manifests: {unknown}"
