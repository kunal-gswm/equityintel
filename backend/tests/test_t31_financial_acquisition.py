"""T31 tests for deterministic financial disclosure acquisition, normalization, and ingestion."""

from __future__ import annotations

import io
import json
from collections.abc import Generator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import create_db_engine, create_session_factory
from app.financials.acquisition import (
    NSE_XBRL_SOURCE_NAME,
    acquire_nse_xbrl_for_symbol,
    extract_metrics_from_pdf_bytes,
    ingest_extracted_periods,
    parse_nse_xbrl_document,
    parse_sec_edgar_companyfacts,
)
from app.main import create_app
from app.market_data.models import MarketObservation
from app.provenance.models import DataSource, NormalizedRecord, RawPayload, SourceRetrieval
from app.quality.models import ValidationResult
from app.ratios.models import RatioResult
from app.reports.pdf import render_research_report_pdf
from app.reports.schemas import ResearchReportGenerateRequest
from app.reports.service import generate_research_report
from app.securities.ingestion import ingest_security_master
from app.securities.schemas import SecurityMasterIngestRequest


@pytest.fixture()
def db_and_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[Session, TestClient], None, None]:
    db_file = tmp_path / "t31_acq.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("EQUITYINTEL_DATABASE_URL", db_url)
    get_settings.cache_clear()

    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(cfg, "head")

    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    app = create_app()
    client = TestClient(app)

    with session_factory() as session:
        yield session, client

    engine.dispose()
    get_settings.cache_clear()


def _build_nse_xbrl_xml(
    *,
    taxonomy: str = "in-bse-fin",
    basis: str = "Consolidated",
    include_annual: bool = True,
    include_quarterly: bool = True,
    include_bs: bool = True,
    bank_npa: bool = False,
) -> bytes:
    ns_uri = f"http://www.bseindia.com/xbrl/fin/2020-03-31/{taxonomy}"
    contexts = ""
    facts = ""

    def _tag(name: str, ctx: str, val: str, unit: str | None = None) -> str:
        u_attr = f' unitRef="{unit}"' if unit else ""
        return f'  <fin:{name} contextRef="{ctx}"{u_attr}>{val}</fin:{name}>\n'

    if include_annual:
        contexts += """
  <xbrli:context id="FourD">
    <xbrli:entity><xbrli:identifier scheme="http://www.nseindia.com">TEST</xbrli:identifier></xbrli:entity>
    <xbrli:period>
      <xbrli:startDate>2024-04-01</xbrli:startDate>
      <xbrli:endDate>2025-03-31</xbrli:endDate>
    </xbrli:period>
  </xbrli:context>"""
        facts += "\n"
        facts += _tag("NatureOfReportStandaloneConsolidated", "FourD", basis)
        facts += _tag("DateOfBoardMeetingWhenFinancialResultsWereApproved", "FourD", "2025-05-15")
        facts += _tag("DateOfStartOfReportingPeriod", "FourD", "2024-04-01")
        facts += _tag("DateOfEndOfReportingPeriod", "FourD", "2025-03-31")
        facts += _tag("RevenueFromOperations", "FourD", "250000000000", "INR")
        facts += _tag("OtherIncome", "FourD", "10000000000", "INR")
        facts += _tag("Income", "FourD", "260000000000", "INR")
        facts += _tag("ProfitBeforeTax", "FourD", "50000000000", "INR")
        facts += _tag("ProfitLossForPeriod", "FourD", "38000000000", "INR")
        facts += _tag("FinanceCosts", "FourD", "15000000000", "INR")
        facts += _tag("DepreciationDepletionAndAmortisationExpense", "FourD", "N/A", "INR")
        facts += _tag(
            "DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
            "FourD",
            "42.50",
            "INRPerShare",
        )
        facts += _tag("CashFlowsFromUsedInOperatingActivities", "FourD", "41000000000", "INR")
        if bank_npa:
            facts += _tag("PercentageOfGrossNpa", "FourD", "1.33", "Pure")
            facts += _tag("PercentageOfNpa", "FourD", "0.43", "Pure")
            facts += _tag("CapitalAdequacyRatio", "FourD", "19.60", "Pure")

    if include_quarterly:
        contexts += """
  <xbrli:context id="OneD">
    <xbrli:entity><xbrli:identifier scheme="http://www.nseindia.com">TEST</xbrli:identifier></xbrli:entity>
    <xbrli:period>
      <xbrli:startDate>2025-01-01</xbrli:startDate>
      <xbrli:endDate>2025-03-31</xbrli:endDate>
    </xbrli:period>
  </xbrli:context>"""
        facts += "\n"
        facts += _tag("NatureOfReportStandaloneConsolidated", "OneD", basis)
        facts += _tag("DateOfBoardMeetingWhenFinancialResultsWereApproved", "OneD", "2025-05-15")
        facts += _tag("DateOfStartOfReportingPeriod", "OneD", "2025-01-01")
        facts += _tag("DateOfEndOfReportingPeriod", "OneD", "2025-03-31")
        facts += _tag("RevenueFromOperations", "OneD", "65000000000", "INR")
        facts += _tag("ProfitLossForPeriod", "OneD", "10000000000", "INR")

    if include_bs:
        contexts += """
  <xbrli:context id="OneI">
    <xbrli:entity><xbrli:identifier scheme="http://www.nseindia.com">TEST</xbrli:identifier></xbrli:entity>
    <xbrli:period>
      <xbrli:instant>2025-03-31</xbrli:instant>
    </xbrli:period>
  </xbrli:context>"""
        facts += "\n"
        facts += _tag("Assets", "OneI", "400000000000", "INR")
        facts += _tag("Equity", "OneI", "180000000000", "INR")
        facts += _tag("Liabilities", "OneI", "220000000000", "INR")
        facts += _tag("CashAndCashEquivalents", "OneI", "30000000000", "INR")
        facts += _tag("Borrowings", "OneI", "120000000000", "INR")

    xml_str = f"""<?xml version="1.0" encoding="UTF-8"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:fin="{ns_uri}">
  <xbrli:unit id="INR"><xbrli:measure>iso4217:INR</xbrli:measure></xbrli:unit>
{contexts}
{facts}
</xbrli:xbrl>"""
    return xml_str.encode("utf-8")


def _make_sample_pdf_bytes(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 780
    for line in lines:
        c.drawString(40, y, line)
        y -= 18
    c.showPage()
    c.save()
    return buf.getvalue()


def test_parse_nse_xbrl_separates_annual_quarterly_and_units() -> None:
    xml_bytes = _build_nse_xbrl_xml(basis="Consolidated", bank_npa=True)
    periods = parse_nse_xbrl_document(
        xml_bytes,
        filing_reference="https://nsearchives.nseindia.com/corporate/xbrl/INDAS_TEST.xml",
    )
    assert len(periods) == 2

    annual = next(p for p in periods if p.reporting_frequency == "annual")
    quarterly = next(p for p in periods if p.reporting_frequency == "quarterly")

    assert annual.reporting_basis == "consolidated"
    assert annual.fiscal_year == "FY2024-25"
    assert annual.published_at == datetime(2025, 5, 15, tzinfo=UTC)
    assert quarterly.period_start == date(2025, 1, 1)

    ann_map = {(i.statement_type, i.metric_key): i for i in annual.items}
    # 250,000,000,000 INR -> 25000.0000 crores
    assert ann_map[("income_statement", "revenue_from_operations")].reported_value == Decimal(
        "25000.0000"
    )
    assert ann_map[("income_statement", "revenue_from_operations")].unit == "crores"
    assert ann_map[("income_statement", "eps")].reported_value == Decimal("42.5000")
    assert ann_map[("income_statement", "eps")].unit == "per_share"
    assert ann_map[("balance_sheet", "total_assets")].reported_value == Decimal("40000.0000")
    assert ann_map[("balance_sheet", "total_debt")].reported_value == Decimal("12000.0000")
    assert ann_map[("balance_sheet", "gross_npa")].unit == "percentage"
    assert ann_map[("balance_sheet", "gross_npa")].reported_value == Decimal("1.3300")
    # Missing/N/A depreciation must not be fabricated as 0
    assert ("income_statement", "depreciation") not in ann_map


def test_parse_sec_edgar_companyfacts_extracts_20f_inr_and_shares() -> None:
    payload = {
        "cik": 1144967,
        "entityName": "HDFC BANK LIMITED",
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "INR": [
                            {
                                "start": "2024-04-01",
                                "end": "2025-03-31",
                                "val": 3100000000000,
                                "form": "20-F",
                                "filed": "2025-07-29",
                            }
                        ]
                    }
                },
                "NetIncomeLoss": {
                    "units": {
                        "INR": [
                            {
                                "start": "2024-04-01",
                                "end": "2025-03-31",
                                "val": 700000000000,
                                "form": "20-F",
                                "filed": "2025-07-29",
                            }
                        ]
                    }
                },
                "WeightedAverageNumberOfDilutedSharesOutstanding": {
                    "units": {
                        "shares": [
                            {
                                "start": "2024-04-01",
                                "end": "2025-03-31",
                                "val": 7650000000,
                                "form": "20-F",
                                "filed": "2025-07-29",
                            }
                        ]
                    }
                },
            }
        },
    }
    periods = parse_sec_edgar_companyfacts(
        json.dumps(payload).encode("utf-8"),
        cik="0001144967",
        target_years={2025},
    )
    assert len(periods) == 1
    p = periods[0]
    assert p.fiscal_year == "FY2024-25"
    assert p.reporting_basis == "consolidated"
    assert p.published_at == datetime(2025, 7, 29, tzinfo=UTC)
    by_key = {i.metric_key: i for i in p.items}
    assert by_key["total_income"].reported_value == Decimal("310000.0000")
    assert by_key["total_income"].unit == "crores"
    assert by_key["weighted_average_diluted_shares"].reported_value == Decimal("765.0000")
    assert by_key["weighted_average_diluted_shares"].unit == "crores"


def test_extract_metrics_from_pdf_normalizes_millions_to_crores() -> None:
    pdf_bytes = _make_sample_pdf_bytes(
        [
            "Standalone Financial Statements (INR in millions)",
            "Revenue from operations 1,25,000.00",
            "Profit for the year 15,000.00",
            "Total Assets 9,50,000.00",
            "Total Equity 2,10,000.00",
        ]
    )
    extracted = extract_metrics_from_pdf_bytes(
        pdf_bytes,
        period_start=date(2024, 4, 1),
        period_end=date(2025, 3, 31),
        reporting_frequency="annual",
        reporting_basis="standalone",
        filing_reference="https://ir.example.com/ar-2025.pdf",
    )
    by_key = {i.metric_key: i for i in extracted.items}
    # 125,000 million = 12,500 crores
    assert by_key["revenue_from_operations"].reported_value == Decimal("12500.0000")
    assert by_key["revenue_from_operations"].unit == "crores"
    assert by_key["profit_after_tax"].reported_value == Decimal("1500.0000")
    assert by_key["total_assets"].reported_value == Decimal("95000.0000")


def test_idempotent_ingestion_and_failed_retrieval_provenance(
    db_and_client: tuple[Session, TestClient],
) -> None:
    db, _ = db_and_client
    ingest_security_master(
        db,
        SecurityMasterIngestRequest(
            exchange="NSE",
            csv_content=(
                "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, ISIN NUMBER\n"
                "RVNL,Rail Vikas Nigam Limited,EQ,11-APR-2019,INE415G01027\n"
            ),
        ),
    )
    from app.securities.models import Security

    sec = db.scalar(select(Security).where(Security.symbol == "RVNL"))
    assert sec is not None
    company = sec.company

    xml_bytes = _build_nse_xbrl_xml(basis="Standalone", include_quarterly=False)
    periods = parse_nse_xbrl_document(
        xml_bytes, filing_reference="https://nsearchives.nseindia.com/xbrl/rvnl.xml"
    )
    source = DataSource(
        provider_name=NSE_XBRL_SOURCE_NAME,
        source_type="EXCHANGE_FILING",
        licensing_status="permitted",
    )
    db.add(source)
    db.commit()
    db.refresh(source)

    first = ingest_extracted_periods(
        db,
        company=company,
        security=sec,
        source=source,
        raw_bytes=xml_bytes,
        content_type="application/xml",
        source_reference="https://nsearchives.nseindia.com/xbrl/rvnl.xml",
        transformation_id="t31.nse_xbrl.v1",
        periods=periods,
        run_analytics=True,
    )
    assert first["created_periods"] == 1
    assert first["created_items"] > 0

    second = ingest_extracted_periods(
        db,
        company=company,
        security=sec,
        source=source,
        raw_bytes=xml_bytes,
        content_type="application/xml",
        source_reference="https://nsearchives.nseindia.com/xbrl/rvnl.xml",
        transformation_id="t31.nse_xbrl.v1",
        periods=periods,
        run_analytics=True,
    )
    assert second["created_periods"] == 0
    assert second["created_items"] == 0

    # Mock HTTP 500 failure on XBRL download to verify failed retrieval provenance
    def _failing_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "integrated-filing-results" in url:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "xbrl": "https://nsearchives.nseindia.com/xbrl/FAIL.xml",
                            "filingDate": "2025-05-15",
                            "nature": "Standalone",
                        }
                    ]
                },
            )
        if "corporates-financial-results" in url:
            return httpx.Response(200, json=[])
        return httpx.Response(500, text="Upstream error")

    with httpx.Client(transport=httpx.MockTransport(_failing_handler)) as mock_client:
        res = acquire_nse_xbrl_for_symbol(db, "RVNL", max_filings=1, client=mock_client)
    assert res["created_periods"] == 0
    failed_ret = db.scalar(
        select(SourceRetrieval).where(SourceRetrieval.retrieval_status == "failed")
    )
    assert failed_ret is not None


def test_end_to_end_acquired_financials_to_quality_ratios_report_and_pdf(
    db_and_client: tuple[Session, TestClient],
) -> None:
    db, client = db_and_client
    ingest_security_master(
        db,
        SecurityMasterIngestRequest(
            exchange="NSE",
            csv_content=(
                "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, ISIN NUMBER\n"
                "RVNL,Rail Vikas Nigam Limited,EQ,11-APR-2019,INE415G01027\n"
            ),
        ),
    )
    from app.securities.models import Security

    sec = db.scalar(select(Security).where(Security.symbol == "RVNL"))
    assert sec is not None
    cid = str(sec.company_id)

    # Onboard RVNL via analyst-reviewed classification + template assignment
    resp = client.post(
        f"/api/v1/securities/companies/{cid}/classification",
        json={
            "sector": "Industrials",
            "industry": "Construction",
            "classification_source": "analyst_reviewed",
            "effective_date": "2025-05-01",
            "auto_assign_template": True,
            "notes": "Verified classification for T31",
        },
    )
    assert resp.status_code == 201

    # Mock NSE XBRL feed + XML download
    xml_bytes = _build_nse_xbrl_xml(basis="Consolidated", include_quarterly=False)

    def _nse_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "integrated-filing-results" in url:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "xbrl": "https://nsearchives.nseindia.com/xbrl/RVNL_2025.xml",
                            "filingDate": "2025-05-15",
                            "nature": "Consolidated",
                        }
                    ]
                },
            )
        if "corporates-financial-results" in url:
            return httpx.Response(200, json=[])
        if url.endswith("RVNL_2025.xml"):
            return httpx.Response(200, content=xml_bytes)
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(_nse_handler)) as mock_client:
        acq_res = acquire_nse_xbrl_for_symbol(db, "RVNL", max_filings=2, client=mock_client)
    assert acq_res["created_periods"] == 1

    # Verify quality + ratios populated automatically
    q_count = len(db.scalars(select(ValidationResult)).all())
    r_count = len(db.scalars(select(RatioResult)).all())
    assert q_count > 0
    assert r_count > 0

    # Seed market observation and generate full research report + PDF
    mkt_src = DataSource(
        provider_name="NSE Market Mock",
        source_type="MARKET_DATA",
        licensing_status="permitted",
    )
    db.add(mkt_src)
    db.commit()
    db.refresh(mkt_src)
    now = datetime.now(UTC)
    mkt_ret = SourceRetrieval(
        data_source_id=mkt_src.id,
        security_id=sec.id,
        retrieved_at=now,
        retrieval_status="succeeded",
        source_reference="https://www.nseindia.com/mock-bhav",
        payload_checksum="b" * 64,
    )
    db.add(mkt_ret)
    db.commit()
    db.refresh(mkt_ret)
    mkt_raw = RawPayload(
        retrieval_id=mkt_ret.id,
        content_type="text/csv",
        raw_content="CLOSE\n350.00\n",
        payload_checksum="b" * 64,
        byte_size=13,
    )
    db.add(mkt_raw)
    db.commit()
    db.refresh(mkt_raw)
    mkt_norm = NormalizedRecord(
        data_source_id=mkt_src.id,
        retrieval_id=mkt_ret.id,
        raw_payload_id=mkt_raw.id,
        record_domain="market_observation",
        transformation_id="t31.test.v1",
        transformed_at=now,
        normalization_status="normalized",
        normalized_data_json={},
    )
    db.add(mkt_norm)
    db.commit()
    db.refresh(mkt_norm)
    db.add(
        MarketObservation(
            security_id=sec.id,
            data_source_id=mkt_src.id,
            retrieval_id=mkt_ret.id,
            normalized_record_id=mkt_norm.id,
            trading_date=date(2025, 5, 15),
            open=Decimal("345.00"),
            high=Decimal("355.00"),
            low=Decimal("340.00"),
            close=Decimal("350.00"),
            volume=100000,
            adjustment_policy="unadjusted",
            currency="INR",
            retrieved_at=now,
        )
    )
    db.commit()

    report = generate_research_report(
        db,
        UUID(cid),
        ResearchReportGenerateRequest(
            security_id=sec.id,
            as_of_date=date(2025, 5, 20),
            reporting_basis="consolidated",
        ),
    )
    assert len(report.sections) == 8
    pdf_bytes = render_research_report_pdf(report)
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 5000
