"""Deterministic tests for T19 PDF export of persisted T18 research reports."""

from collections.abc import Generator
from datetime import date
from io import BytesIO
from pathlib import Path
from uuid import uuid4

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
