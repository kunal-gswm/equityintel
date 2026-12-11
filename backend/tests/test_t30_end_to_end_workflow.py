"""T30 end-to-end integration tests for the 6 regression companies and workflow blockers."""

from collections.abc import Generator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import create_db_engine, create_session_factory
from app.financials.models import FinancialLineItem, FinancialPeriod
from app.main import create_app
from app.market_data.models import MarketObservation
from app.provenance.models import DataSource, NormalizedRecord, RawPayload, SourceRetrieval
from app.securities.ingestion import ingest_security_master
from app.securities.models import Company
from app.securities.schemas import SecurityMasterIngestRequest


@pytest.fixture()
def db_and_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[Session, TestClient], None, None]:
    db_file = tmp_path / "t30_e2e.db"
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


def _resolve(client: TestClient, sym: str) -> tuple[UUID, UUID]:
    res = client.get("/api/v1/securities/search", params={"q": sym})
    assert res.status_code == 200
    m = res.json()["matches"][0]
    return UUID(m["company_id"]), UUID(m["security_id"])


def test_t30_six_company_end_to_end_research_workflow(
    db_and_client: tuple[Session, TestClient],
) -> None:
    """Validate search, readiness, onboarding, data coverage, reports, and PDF for all 6."""
    db, client = db_and_client
    nse_csv = (
        "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, ISIN NUMBER\n"
        "IREDA,Indian Renewable Energy Development Agency Limited,EQ,29-NOV-2023,INE202E01016\n"
        "INFY,Infosys Limited,EQ,08-FEB-1995,INE009A01021\n"
        "IRFC,Indian Railway Finance Corporation Limited,EQ,29-JAN-2021,INE053F01010\n"
        "RVNL,Rail Vikas Nigam Limited,EQ,11-APR-2019,INE415G01027\n"
        "TCS,Tata Consultancy Services Limited,EQ,25-AUG-2004,INE467B01029\n"
        "HDFCBANK,HDFC Bank Limited,EQ,08-NOV-1995,INE040A01034\n"
    )
    ingest_security_master(db, SecurityMasterIngestRequest(exchange="NSE", csv_content=nse_csv))

    ireda_c, ireda_s = _resolve(client, "IREDA")
    infy_c, infy_s = _resolve(client, "INFY")
    irfc_c, irfc_s = _resolve(client, "IRFC")
    rvnl_c, rvnl_s = _resolve(client, "RVNL")
    tcs_c, tcs_s = _resolve(client, "TCS")
    hdfc_c, hdfc_s = _resolve(client, "HDFCBANK")

    # Seed legacy classification on IREDA and INFY (no persisted review record)
    db.get(Company, ireda_c).sector = "Financial Services"
    db.get(Company, ireda_c).industry = "NBFC"
    db.get(Company, infy_c).sector = "Information Technology"
    db.get(Company, infy_c).industry = "IT Services"
    db.commit()

    # Onboard IRFC and RVNL via analyst-reviewed classification + template assignment
    for cid, sec, ind in (
        (irfc_c, "Financial Services", "NBFC"),
        (rvnl_c, "Industrials", "Construction"),
    ):
        assert (
            client.post(
                f"/api/v1/securities/companies/{cid}/classification",
                json={
                    "sector": sec,
                    "industry": ind,
                    "classification_source": "analyst_reviewed",
                    "effective_date": "2026-01-01",
                    "auto_assign_template": True,
                    "notes": "Verified classification for T30",
                },
            ).status_code
            == 201
        )

    # Seed provenance + market bars for IREDA, INFY, IRFC, RVNL + financials for IREDA & INFY
    now = datetime.now(UTC)
    src = DataSource(
        provider_name="T30 Permitted Source",
        source_type="EXCHANGE_FILING",
        licensing_status="permitted",
        is_active=True,
    )
    db.add(src)
    db.flush()
    ret = SourceRetrieval(
        data_source_id=src.id,
        retrieved_at=now,
        published_at=datetime(2026, 2, 15, tzinfo=UTC),
        retrieval_status="succeeded",
        source_reference="t30:filings",
        payload_checksum="a" * 64,
    )
    db.add(ret)
    db.flush()
    rp = RawPayload(
        retrieval_id=ret.id,
        content_type="application/json",
        raw_content="{}",
        payload_checksum="a" * 64,
        byte_size=2,
    )
    db.add(rp)
    db.flush()
    norm = NormalizedRecord(
        data_source_id=src.id,
        retrieval_id=ret.id,
        raw_payload_id=rp.id,
        record_domain="financial_statement",
        transformation_id="t30.fixture.v1",
        transformed_at=now,
        normalization_status="normalized",
        normalized_data_json={},
    )
    db.add(norm)
    db.flush()

    for sid, px in (
        (ireda_s, Decimal("180")),
        (infy_s, Decimal("1550")),
        (irfc_s, Decimal("145")),
        (rvnl_s, Decimal("410")),
    ):
        db.add(
            MarketObservation(
                security_id=sid,
                data_source_id=src.id,
                retrieval_id=ret.id,
                normalized_record_id=norm.id,
                trading_date=date(2026, 3, 30),
                open=px,
                high=px,
                low=px,
                close=px,
                volume=100000,
                adjustment_policy="unadjusted",
                currency="INR",
                retrieved_at=now,
            )
        )

    for cid, basis, key, val in (
        (ireda_c, "standalone", "net_interest_income", Decimal("5000")),
        (infy_c, "consolidated", "revenue_from_operations", Decimal("150000")),
    ):
        fp = FinancialPeriod(
            company_id=cid,
            period_start=date(2025, 4, 1),
            period_end=date(2026, 3, 31),
            fiscal_year="FY2025-26",
            reporting_frequency="annual",
            reporting_basis=basis,
            published_at=datetime(2026, 2, 15, tzinfo=UTC),
            currency="INR",
            data_source_id=src.id,
            retrieval_id=ret.id,
            normalized_record_id=norm.id,
        )
        db.add(fp)
        db.flush()
        db.add(
            FinancialLineItem(
                financial_period_id=fp.id,
                statement_type="income_statement",
                metric_key=key,
                original_label=key,
                reported_value=val,
                unit="crores",
                data_source_id=src.id,
                retrieval_id=ret.id,
                normalized_record_id=norm.id,
            )
        )
    db.commit()

    # 1. IREDA & INFY start blocked in readiness (legacy assignment gap) until explicitly reviewed
    for cid, sid in ((ireda_c, ireda_s), (infy_c, infy_s)):
        prof = client.get(
            f"/api/v1/securities/companies/{cid}/research-profile",
            params={"security_id": str(sid), "as_of_date": "2026-03-31"},
        ).json()
        assert prof["classification"]["onboarding_state"] == "template_assignment_pending"
        assert prof["expected_report_outcome"] == "blocked"

    # Explicitly review & assign IREDA & INFY (simulating CompanyOnboardingPanel fix)
    for cid, sec, ind in (
        (ireda_c, "Financial Services", "NBFC"),
        (infy_c, "Information Technology", "IT Services"),
    ):
        up = client.post(
            f"/api/v1/securities/companies/{cid}/classification",
            json={
                "sector": sec,
                "industry": ind,
                "classification_source": "analyst_reviewed",
                "effective_date": "2026-03-01",
                "auto_assign_template": True,
                "notes": "Explicit analyst confirmation of legacy pilot company",
            },
        )
        assert up.status_code == 201
        assert up.json()["onboarding_state"] == "research_ready"

    # 2. IREDA, INFY, IRFC, RVNL generate truthful partial reports + valid PDFs
    for cid, sid in (
        (ireda_c, ireda_s),
        (infy_c, infy_s),
        (irfc_c, irfc_s),
        (rvnl_c, rvnl_s),
    ):
        rep = client.post(
            f"/api/v1/reports/companies/{cid}/generate",
            json={"security_id": str(sid), "as_of_date": "2026-03-31"},
        )
        assert rep.status_code == 201
        rep_json = rep.json()
        assert len(rep_json["sections"]) == 8
        assert len(rep_json["missing_data_json"]) > 0
        assert len(rep_json["content_checksum"]) == 64
        assert len(rep_json["sections"]) == 8
        pdf = client.get(f"/api/v1/reports/{rep_json['id']}/pdf")
        assert pdf.status_code == 200
        assert pdf.content.startswith(b"%PDF-")

    # 3. TCS & HDFCBANK remain blocked (classification_pending)
    for cid, sid in ((tcs_c, tcs_s), (hdfc_c, hdfc_s)):
        prof = client.get(
            f"/api/v1/securities/companies/{cid}/research-profile",
            params={"security_id": str(sid), "as_of_date": "2026-03-31"},
        ).json()
        assert prof["classification"]["onboarding_state"] == "classification_pending"
        assert prof["expected_report_outcome"] == "blocked"
        assert (
            client.post(
                f"/api/v1/reports/companies/{cid}/generate",
                json={"security_id": str(sid), "as_of_date": "2026-03-31"},
            ).status_code
            == 422
        )
