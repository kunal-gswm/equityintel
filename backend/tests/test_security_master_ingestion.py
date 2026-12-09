"""Tests for T25 permitted security-master ingestion, deduplication, and coverage."""

from collections.abc import Generator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import create_db_engine, create_session_factory
from app.main import create_app
from app.provenance.models import DataSource, NormalizedRecord, RawPayload, SourceRetrieval
from app.securities.ingestion import get_security_master_coverage, ingest_security_master
from app.securities.models import Company, IsinIssuer, Security, SecuritySymbolHistory
from app.securities.schemas import SecurityMasterIngestRequest
from app.securities.service import ValidationDomainError

NSE_SAMPLE_CSV = (
    "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, "
    "PAID UP VALUE, MARKET LOT, ISIN NUMBER, FACE VALUE\n"
    "TCS,Tata Consultancy Services Limited,EQ,25-AUG-2004,1,1,INE467B01029,1\n"
    "RELIANCE,Reliance Industries Limited,EQ,29-NOV-1995,10,1,INE002A01018,10\n"
    "INFY,Infosys Limited,EQ,08-FEB-1995,5,1,INE009A01021,5\n"
)

BSE_SAMPLE_CSV = """Security Code,Security Id,Issuer Name,Group,ISIN No,Status,Listing Date
532540,TCS,Tata Consultancy Services Limited,A,INE467B01029,Active,2004-08-25
500325,RELIANCE,Reliance Industries Limited,A,INE002A01018,Active,1995-11-29
"""


@pytest.fixture()
def db_and_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[Session, TestClient], None, None]:
    db_file = tmp_path / "t25_security_master.db"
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


def test_nse_and_bse_ingestion_resolves_shared_issuers_idempotently(
    db_and_client: tuple[Session, TestClient],
) -> None:
    db, client = db_and_client

    nse_report = ingest_security_master(
        db,
        SecurityMasterIngestRequest(exchange="NSE", csv_content=NSE_SAMPLE_CSV),
    )
    assert nse_report.total_rows == 3
    assert nse_report.valid_rows == 3
    assert nse_report.invalid_rows == 0
    assert nse_report.created_companies == 3
    assert nse_report.created_securities == 3
    assert nse_report.raw_payload_id is not None

    # Re-running the exact same NSE CSV is completely idempotent
    nse_rerun = ingest_security_master(
        db,
        SecurityMasterIngestRequest(exchange="NSE", csv_content=NSE_SAMPLE_CSV),
    )
    assert nse_rerun.created_companies == 0
    assert nse_rerun.created_securities == 0
    assert nse_rerun.updated_securities == 0
    assert nse_rerun.unchanged_securities == 3

    # Ingesting BSE listings with matching ISINs reuses existing Companies and IsinIssuers
    bse_report = ingest_security_master(
        db,
        SecurityMasterIngestRequest(exchange="BSE", csv_content=BSE_SAMPLE_CSV),
    )
    assert bse_report.created_companies == 0
    assert bse_report.created_securities == 2
    assert bse_report.invalid_rows == 0

    coverage = client.get("/api/v1/securities/coverage")
    assert coverage.status_code == 200
    cov_data = coverage.json()
    assert cov_data["total_companies"] == 3
    assert cov_data["total_securities"] == 5
    assert cov_data["nse_securities"] == 3
    assert cov_data["bse_securities"] == 2
    assert cov_data["distinct_isins"] == 3
    assert cov_data["active_securities"] == 5

    # Search for TCS now returns both NSE and BSE listings linked to the same company
    search = client.get("/api/v1/securities/search", params={"q": "TCS"})
    assert search.status_code == 200
    sdata = search.json()
    assert sdata["resolution_status"] == "ambiguous"
    assert len(sdata["matches"]) == 2
    assert {m["exchange"] for m in sdata["matches"]} == {"NSE", "BSE"}
    assert len({m["company_id"] for m in sdata["matches"]}) == 1

    # Provenance trail exists for the ingestion batch
    raw_rec = db.scalar(select(RawPayload).where(RawPayload.id == nse_report.raw_payload_id))
    assert raw_rec is not None
    norm_rec = db.scalar(
        select(NormalizedRecord).where(
            NormalizedRecord.raw_payload_id == nse_report.raw_payload_id
        )
    )
    assert norm_rec is not None


def test_symbol_change_and_invalid_row_handling(
    db_and_client: tuple[Session, TestClient],
) -> None:
    db, client = db_and_client

    ingest_security_master(
        db,
        SecurityMasterIngestRequest(exchange="NSE", csv_content=NSE_SAMPLE_CSV),
    )

    renamed_csv = """SYMBOL,NAME OF COMPANY,SERIES,DATE OF LISTING,ISIN NUMBER
TCSNEW,Tata Consultancy Services Limited,EQ,25-AUG-2004,INE467B01029
BADSYM,Invalid Co,EQ,25-AUG-2004,NOT_AN_ISIN
"""
    resp = client.post(
        "/api/v1/securities/ingest",
        json={"exchange": "NSE", "csv_content": renamed_csv, "as_of_date": "2026-03-31"},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["symbol_changes_recorded"] == 1
    assert data["updated_securities"] == 1
    assert data["invalid_rows"] == 1
    assert data["errors"][0]["symbol"] == "BADSYM"

    # Historical symbol TCS still resolves via SecuritySymbolHistory
    hist = db.scalars(select(SecuritySymbolHistory)).all()
    assert len(hist) == 1
    assert hist[0].old_symbol == "TCS"
    assert hist[0].new_symbol == "TCSNEW"

    search_old = client.get("/api/v1/securities/search", params={"q": "TCS"})
    assert search_old.status_code == 200
    assert search_old.json()["matches"][0]["match_reason"] == "historical_symbol"


def test_prohibited_source_and_fail_on_invalid_preserve_failed_retrieval(
    db_and_client: tuple[Session, TestClient],
) -> None:
    db, _ = db_and_client

    prohibited = DataSource(
        provider_name="Blocked Master",
        source_type="REFERENCE_MASTER",
        licensing_status="prohibited",
    )
    db.add(prohibited)
    db.commit()

    with pytest.raises(ValidationDomainError, match="prohibited"):
        ingest_security_master(
            db,
            SecurityMasterIngestRequest(
                data_source_id=prohibited.id,
                exchange="NSE",
                csv_content=NSE_SAMPLE_CSV,
            ),
        )

    bad_csv = """SYMBOL,NAME OF COMPANY,SERIES,DATE OF LISTING,ISIN NUMBER
BADSYM,Invalid Co,EQ,25-AUG-2004,BADISIN
"""
    with pytest.raises(ValidationDomainError, match="invalid row"):
        ingest_security_master(
            db,
            SecurityMasterIngestRequest(
                exchange="NSE",
                csv_content=bad_csv,
                fail_on_invalid=True,
            ),
        )

    failed_retrievals = db.scalars(
        select(SourceRetrieval).where(SourceRetrieval.retrieval_status == "failed")
    ).all()
    assert len(failed_retrievals) == 1
    assert get_security_master_coverage(db).total_securities == 0
    assert db.scalar(select(IsinIssuer)) is None
    assert db.scalar(select(Company)) is None
    assert db.scalar(select(Security)) is None
