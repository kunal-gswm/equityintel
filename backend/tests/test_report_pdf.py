"""Deterministic tests for T19 PDF export of persisted T18 research reports."""

from collections.abc import Generator
from datetime import date
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import Base, create_db_engine, create_session_factory, get_db
from app.main import create_app
from tests.test_reports import (
    _add_period,
    _seed_company_security_provenance,
    _seed_market_and_technical,
)


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_report_pdf.db"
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


def _extract_pdf_text(pdf_bytes: bytes) -> tuple[int, str]:
    reader = PdfReader(BytesIO(pdf_bytes))
    text = "\n".join((page.extract_text() or "") for page in reader.pages)
    return len(reader.pages), text


def test_pdf_export_valid_full_report_structure_and_non_mutation(
    client: TestClient,
    db_session: Session,
) -> None:
    cid, sid, src, ret, norm = _seed_company_security_provenance(
        client, "PDF Export Co", sector="Manufacturing", symbol="PDFEX", isin="INE005A01001"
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
        ],
    )
    today = date.today()
    today_str = today.isoformat()
    _seed_market_and_technical(
        db_session, sid, src, ret, norm, trading_date=today, close_price="90.00"
    )
    vr = client.post(
        f"/api/v1/valuations/companies/{cid}/calculate",
        json={"method_id": "pe", "valuation_date": today_str, "security_id": sid},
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

    long_note = "Long analyst note: " + " ".join(
        f"observation_{i}_consistent_margin_profile" for i in range(40)
    )
    rep_resp = client.post(
        f"/api/v1/reports/companies/{cid}/generate",
        json={
            "as_of_date": today_str,
            "security_id": sid,
            "analyst_notes": {"executive_summary": long_note},
        },
    )
    assert rep_resp.status_code == 201, rep_resp.text
    rep = rep_resp.json()
    report_id = rep["id"]

    # Export PDF twice
    pdf1 = client.get(f"/api/v1/reports/{report_id}/pdf")
    assert pdf1.status_code == 200
    assert pdf1.headers["content-type"] == "application/pdf"
    assert f"PDFEX_{today_str}_{report_id[:8]}.pdf" in pdf1.headers["content-disposition"]
    assert pdf1.content.startswith(b"%PDF")

    pdf2 = client.get(f"/api/v1/reports/{report_id}/pdf")
    assert pdf2.status_code == 200
    assert pdf2.content == pdf1.content

    # Persisted report and checksum remain unchanged; no duplicate report created
    after = client.get(f"/api/v1/reports/{report_id}").json()
    assert after["content_checksum"] == rep["content_checksum"]
    assert len(client.get(f"/api/v1/reports/companies/{cid}/history").json()) == 1

    page_count, text = _extract_pdf_text(pdf1.content)
    assert page_count >= 2
    for heading in [
        "1. Cover & Scope",
        "2. Executive Summary",
        "3. Financial Analysis & Quality",
        "4. Market & Technical Analysis",
        "5. Valuation & Assumptions",
        "6. Investor-Principle Checklists",
        "7. Risk Register & Stress Tests",
        "8. Limitations, Missing Data & Methodology",
    ]:
        assert heading in text

    # Ordered sections check
    positions = [
        text.index(h)
        for h in [
            "1. Cover & Scope",
            "2. Executive Summary",
            "3. Financial Analysis & Quality",
            "4. Market & Technical Analysis",
            "5. Valuation & Assumptions",
            "6. Investor-Principle Checklists",
            "7. Risk Register & Stress Tests",
            "8. Limitations, Missing Data & Methodology",
        ]
    ]
    assert positions == sorted(positions)

    # Claim classifications, provenance, checksum, and long wrapped note present
    assert "[REPORTED FACT]" in text
    assert "[CALCULATED RESULT]" in text
    assert "[ANALYST ASSUMPTION]" in text
    assert "[INTERPRETATION]" in text
    assert report_id in text
    assert rep["content_checksum"][:16] in text
    assert "observation_39_consistent_margin_profile" in text


def test_pdf_export_missing_and_partial_data_and_404(client: TestClient) -> None:
    assert client.get(f"/api/v1/reports/{uuid4()}/pdf").status_code == 404

    cid, sid, src, ret, norm = _seed_company_security_provenance(
        client, "Partial PDF Co", sector="Banking", symbol="PPDF", isin="INE005A01002"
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
    rep = client.post(
        f"/api/v1/reports/companies/{cid}/generate",
        json={"as_of_date": "2026-06-01", "security_id": sid},
    ).json()
    pdf_resp = client.get(f"/api/v1/reports/{rep['id']}/pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.content.startswith(b"%PDF")
    _, text = _extract_pdf_text(pdf_resp.content)
    assert "FIN_BS_ACCOUNTING_IDENTITY" in text
    assert "No eligible valuation runs available." in text
    assert "No eligible risk assessment available." in text


def test_pdf_preserves_every_section_claim_and_unknown_claim_type(
    client: TestClient,
    db_session: Session,
) -> None:
    from app.reports.models import ResearchReportRun, ResearchReportSection

    cid, _, _, _, _ = _seed_company_security_provenance(
        client, "Claim Full Co", sector="Manufacturing", symbol="CLMF", isin="INE005A01003"
    )
    run = ResearchReportRun(
        company_id=UUID(cid),
        template_id="non_financial_operating_company",
        template_revision="1.0.0",
        as_of_date=date(2026, 6, 1),
        reporting_basis="consolidated",
        report_catalogue_version="research_report.v1",
        report_catalogue_revision="1.0.0",
        input_snapshot_json={"company_id": cid},
        data_coverage_json={"financial_analysis": "complete"},
        missing_data_json=[],
        limitations_json=["Deterministic test limitation"],
        methodology_json={"report_catalogue_version": "research_report.v1"},
        disclaimer="Informational research only.",
        content_checksum="c" * 64,
        created_by="test",
    )
    sections_data = [
        (
            1,
            "cover",
            "Cover & Scope",
            {"company_name": "Claim Full Co Ltd", "template_id": "non_financial_operating_company"},
            [
                {
                    "claim_type": "reported_fact",
                    "label": "company_identity",
                    "statement": "Claim Full Co Ltd (Manufacturing)",
                    "source_ref": {"company_id": cid},
                },
                {
                    "claim_type": "calculated_result",
                    "label": "sector_template",
                    "statement": "Resolved sector template non_financial_operating_company.",
                    "source_ref": {"template_id": "non_financial_operating_company"},
                },
            ],
        ),
        (
            2,
            "executive_summary",
            "Executive Summary",
            {"coverage": {"financial_analysis": "complete"}},
            [
                {
                    "claim_type": "interpretation",
                    "label": "executive_summary.overview",
                    "statement": "Executive summary overview statement.",
                    "source_ref": {"template_id": "non_financial_operating_company"},
                },
            ],
        ),
        (
            3,
            "financial_analysis",
            "Financial Analysis & Quality",
            {
                "period_end": "2026-03-31",
                "reporting_basis": "consolidated",
                "currency": "INR",
                "t10_quality": {"evaluated_count": 4, "failed_error_rules": []},
                "reported_facts": [
                    {
                        "statement_type": "income_statement",
                        "metric_key": "revenue_from_operations",
                        "value": "1000.00",
                        "unit": "crores",
                        "period_end": "2026-03-31",
                        "source_ref": {"financial_period_id": "fp-1"},
                    }
                ],
                "calculated_results": [
                    {
                        "kind": "ratio",
                        "id": "roe",
                        "value": "0.25",
                        "unit": "ratio",
                        "status": "calculated",
                        "period_end": "2026-03-31",
                        "source_ref": {"ratio_result_id": "rat-1"},
                    }
                ],
            },
            [
                {
                    "claim_type": "reported_fact",
                    "label": "income_statement.revenue_from_operations",
                    "statement": "Reported revenue=1000.00 crores.",
                    "source_ref": {"financial_period_id": "fp-1"},
                },
                {
                    "claim_type": "calculated_result",
                    "label": "ratio.roe",
                    "statement": "T11 roe=0.25 (calculated).",
                    "source_ref": {"ratio_result_id": "rat-1"},
                },
                {
                    "claim_type": "analyst_assumption",
                    "label": "financial_analysis.analyst_note",
                    "statement": "Financial section analyst note.",
                    "source_ref": {"attribution": "analyst_request_note"},
                },
                {
                    "claim_type": "interpretation",
                    "label": "financial_analysis.summary",
                    "statement": "Financial section interpretation statement.",
                    "source_ref": {"financial_period_id": "fp-1"},
                },
            ],
        ),
        (
            4,
            "technical_analysis",
            "Market & Technical Analysis",
            {
                "latest_market_observation": {
                    "trading_date": "2026-06-01",
                    "close": "90.00",
                    "unit": "INR_PER_SHARE",
                    "adjustment_policy": "unadjusted",
                    "source_ref": {"market_observation_id": "mo-1"},
                },
                "indicators": [
                    {
                        "indicator_id": "sma",
                        "parameter_key": "period=20",
                        "value": "88.5",
                        "unit": "INR_PER_SHARE",
                        "status": "calculated",
                        "trading_date": "2026-06-01",
                        "source_ref": {"technical_indicator_result_id": "ti-1"},
                    }
                ],
            },
            [
                {
                    "claim_type": "reported_fact",
                    "label": "market.latest_close",
                    "statement": "Latest close is 90.00.",
                    "source_ref": {"market_observation_id": "mo-1"},
                },
                {
                    "claim_type": "calculated_result",
                    "label": "technical.sma.period=20",
                    "statement": "T13 sma=88.5.",
                    "source_ref": {"technical_indicator_result_id": "ti-1"},
                },
            ],
        ),
        (
            5,
            "valuation",
            "Valuation & Assumptions",
            {
                "valuations": [
                    {
                        "method_id": "pe",
                        "suitability_tier": "eligible",
                        "status": "calculated",
                        "intrinsic_value_per_share": None,
                        "multiple_value": "12.0",
                        "currency": "INR",
                        "assumptions": {"note": "trailing"},
                        "source_ref": {"valuation_run_id": "vr-1"},
                    }
                ]
            },
            [
                {
                    "claim_type": "calculated_result",
                    "label": "valuation.pe",
                    "statement": "T15 pe multiple=12.0.",
                    "source_ref": {"valuation_run_id": "vr-1"},
                },
                {
                    "claim_type": "analyst_assumption",
                    "label": "valuation.pe.assumptions",
                    "statement": "Valuation assumption statement.",
                    "source_ref": {"valuation_run_id": "vr-1"},
                },
                {
                    "claim_type": "interpretation",
                    "label": "valuation.summary",
                    "statement": "Valuation section interpretation statement.",
                    "source_ref": {"valuation_run_id": "vr-1"},
                },
            ],
        ),
        (
            6,
            "investor_frameworks",
            "Investor-Principle Checklists",
            {
                "results": [
                    {
                        "framework_id": "buffett_inspired",
                        "criterion_id": "BUF_PROFITABILITY_CONSISTENCY",
                        "status": "pass",
                        "explanation": "Margin >= 15%",
                        "period_end": "2026-03-31",
                        "source_ref": {"framework_assessment_run_id": "fw-1"},
                    }
                ]
            },
            [
                {
                    "claim_type": "calculated_result",
                    "label": "framework.buffett_inspired.BUF_PROFITABILITY_CONSISTENCY",
                    "statement": "BUF_PROFITABILITY_CONSISTENCY=pass",
                    "source_ref": {"framework_assessment_run_id": "fw-1"},
                },
                {
                    "claim_type": "interpretation",
                    "label": "investor_frameworks.summary",
                    "statement": "Frameworks interpretation statement.",
                    "source_ref": {"framework_assessment_run_id": "fw-1"},
                },
            ],
        ),
        (
            7,
            "risk_register",
            "Risk Register & Stress Tests",
            {
                "entries": [
                    {
                        "rule_id": "RISK_FIN_HIGH_LEVERAGE",
                        "risk_category": "financial",
                        "assessment_status": "assessed",
                        "likelihood": "low",
                        "impact": "low",
                        "source_ref": {"risk_assessment_run_id": "rk-1"},
                    }
                ]
            },
            [
                {
                    "claim_type": "calculated_result",
                    "label": "risk.RISK_FIN_HIGH_LEVERAGE",
                    "statement": "T16 RISK_FIN_HIGH_LEVERAGE low/low.",
                    "source_ref": {"risk_assessment_run_id": "rk-1"},
                },
                {
                    "claim_type": "interpretation",
                    "label": "risk_register.summary",
                    "statement": "Risk section interpretation statement.",
                    "source_ref": {"risk_assessment_run_id": "rk-1"},
                },
            ],
        ),
        (
            8,
            "limitations_and_methodology",
            "Limitations, Missing Data & Methodology",
            {"missing_data": [], "limitations": ["Deterministic test limitation"]},
            [
                {
                    "claim_type": "interpretation",
                    "label": "limitations_and_methodology.summary",
                    "statement": "Limitations section interpretation statement.",
                    "source_ref": {"methodology": "research_report.v1"},
                },
                {
                    "claim_type": "custom_observation",
                    "label": "limitations.custom",
                    "statement": "Custom neutral claim preserved.",
                    "source_ref": {"note_id": "cust-99"},
                },
            ],
        ),
    ]
    for order, skey, stitle, sjson, sclaims in sections_data:
        run.sections.append(
            ResearchReportSection(
                section_key=skey,
                section_title=stitle,
                section_order=order,
                coverage_status="complete",
                summary_text=f"Summary for {skey}.",
                structured_content_json=sjson,
                claims_json=sclaims,
                missing_data_json=[],
                limitations_json=[],
            )
        )
    db_session.add(run)
    db_session.commit()

    p1 = client.get(f"/api/v1/reports/{run.id}/pdf")
    p2 = client.get(f"/api/v1/reports/{run.id}/pdf")
    assert p1.status_code == 200
    assert p1.content == p2.content

    _, text = _extract_pdf_text(p1.content)
    for expected in [
        "[REPORTED FACT]",
        "[CALCULATED RESULT]",
        "[ANALYST ASSUMPTION]",
        "[INTERPRETATION]",
        "[CUSTOM_OBSERVATION]",
        "Financial section analyst note.",
        "Financial section interpretation statement.",
        "Valuation section interpretation statement.",
        "Frameworks interpretation statement.",
        "Risk section interpretation statement.",
        "Limitations section interpretation statement.",
        "Custom neutral claim preserved.",
        "note_id=cust-99",
        # Full content of claims matched to structured table rows must also be preserved:
        "Reported revenue=1000.00 crores.",
        "financial_period_id=fp-1",
        "T11 roe=0.25 (calculated).",
        "ratio_result_id=rat-1",
        "Latest close is 90.00.",
        "market_observation_id=mo-1",
        "T13 sma=88.5.",
        "technical_indicator_result_id=ti-1",
        "T15 pe multiple=12.0.",
        "valuation_run_id=vr-1",
        "BUF_PROFITABILITY_CONSISTENCY=pass",
        "framework_assessment_run_id=fw-1",
        "T16 RISK_FIN_HIGH_LEVERAGE low/low.",
        "risk_assessment_run_id=rk-1",
    ]:
        assert expected in text

    # Persisted checksum and record untouched
    db_session.refresh(run)
    assert run.content_checksum == "c" * 64
