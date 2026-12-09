"""Tests for T27 batch company-profile enrichment, scale, coverage, and RVNL onboarding."""

import time
from collections.abc import Generator
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import create_db_engine, create_session_factory
from app.main import create_app
from app.provenance.models import DataSource, SourceRetrieval
from app.sector_templates.models import SectorTemplateAssignment
from app.securities.enrichment import (
    get_classification_coverage,
    preview_enrichment_candidates,
    run_batch_enrichment,
)
from app.securities.ingestion import ingest_security_master
from app.securities.schemas import (
    BatchEnrichmentRequest,
    EnrichmentRecordInput,
    SecurityMasterIngestRequest,
)
from app.securities.service import ValidationDomainError


@pytest.fixture()
def db_and_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[Session, TestClient], None, None]:
    db_file = tmp_path / "t27_enrichment.db"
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


def test_rvnl_batch_enrichment_review_and_report_gating(
    db_and_client: tuple[Session, TestClient],
) -> None:
    db, client = db_and_client

    rvnl_csv = (
        "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, "
        "MARKET LOT, ISIN NUMBER, FACE VALUE\n"
        "RVNL,Rail Vikas Nigam Limited,EQ,11-APR-2019,10,1,INE415G01027,10\n"
    )
    ingest_security_master(db, SecurityMasterIngestRequest(exchange="NSE", csv_content=rvnl_csv))

    preview = client.get("/api/v1/securities/enrichment/preview", params={"exchange": "NSE"})
    assert preview.status_code == 200
    assert preview.json()["total_eligible"] == 1
    assert preview.json()["candidates"][0]["symbols"] == ["RVNL"]
    company_id = preview.json()["candidates"][0]["company_id"]

    # Dry-run does not persist
    dry = client.post(
        "/api/v1/securities/enrichment/batches",
        json={
            "exchange": "NSE",
            "dry_run": True,
            "require_review": True,
            "records": [
                {
                    "isin": "INE415G01027",
                    "symbol": "RVNL",
                    "legal_name": "Rail Vikas Nigam Limited",
                    "sector": "Industrials",
                    "industry": "Construction",
                    "source_classification_text": "BSE Macro: Industrials | Sector: Construction",
                    "source_reference": "BSE/NSE RVNL classification disclosure",
                    "effective_date": "2026-03-01",
                }
            ],
        },
    )
    assert dry.status_code == 201
    assert dry.json()["dry_run"] is True
    assert dry.json()["awaiting_review_count"] == 1
    assert get_classification_coverage(db).awaiting_review == 0

    # Persisted batch sets awaiting_review and leaves RVNL gated from reports
    batch_resp = client.post(
        "/api/v1/securities/enrichment/batches",
        json={
            "exchange": "NSE",
            "dry_run": False,
            "require_review": True,
            "records": [
                {
                    "isin": "INE415G01027",
                    "symbol": "RVNL",
                    "legal_name": "Rail Vikas Nigam Limited",
                    "sector": "Industrials",
                    "industry": "Construction",
                    "source_classification_text": "BSE Macro: Industrials | Sector: Construction",
                    "source_reference": "BSE/NSE RVNL classification disclosure",
                    "effective_date": "2026-03-01",
                }
            ],
        },
    )
    assert batch_resp.status_code == 201
    bdata = batch_resp.json()
    assert bdata["awaiting_review_count"] == 1
    assert bdata["assigned_templates_count"] == 0

    assert (
        client.post(
            f"/api/v1/reports/companies/{company_id}/generate",
            json={"as_of_date": "2026-03-31"},
        ).status_code
        == 422
    )

    # Analyst review approves and assigns non_financial_operating_company
    rev = client.post(
        f"/api/v1/securities/companies/{company_id}/classification/review",
        json={
            "decision": "approve",
            "reviewed_by": "analyst_t27",
            "review_notes": "Confirmed Industrials / Construction classification",
            "effective_date": "2026-03-01",
            "assign_template": True,
        },
    )
    assert rev.status_code == 200
    assert rev.json()["onboarding_state"] == "research_ready"
    assert rev.json()["applicable_template_id"] == "non_financial_operating_company"

    rep = client.post(
        f"/api/v1/reports/companies/{company_id}/generate",
        json={"as_of_date": "2026-03-31"},
    )
    assert rep.status_code == 201
    assert rep.json()["template_id"] == "non_financial_operating_company"

    cov = client.get("/api/v1/securities/classification-coverage").json()
    assert cov["research_ready_companies"] == 1
    assert cov["active_template_assignments"] == 1


def test_batch_validation_conflicts_protection_and_idempotency(
    db_and_client: tuple[Session, TestClient],
) -> None:
    db, client = db_and_client

    csv_master = (
        "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, ISIN NUMBER\n"
        "COONE,Company One Limited,EQ,01-JAN-2020,INE001A01011\n"
        "COTWO,Company Two Limited,EQ,01-JAN-2020,INE002A01012\n"
        "COTHREE,Company Three Limited,EQ,01-JAN-2020,INE003A01013\n"
        "COFOUR,Company Four Limited,EQ,01-JAN-2020,INE004A01014\n"
    )
    ingest_security_master(db, SecurityMasterIngestRequest(exchange="NSE", csv_content=csv_master))

    # Protect analyst-reviewed verified classification on COONE
    c1 = preview_enrichment_candidates(db, limit=10).candidates[0]
    coone_id = next(
        c.company_id
        for c in preview_enrichment_candidates(db, limit=10).candidates
        if "COONE" in c.symbols
    )
    assert c1 is not None
    client.post(
        f"/api/v1/securities/companies/{coone_id}/classification",
        json={
            "sector": "Information Technology",
            "industry": "IT Services",
            "classification_source": "analyst_reviewed",
            "auto_assign_template": True,
        },
    )

    batch = run_batch_enrichment(
        db,
        BatchEnrichmentRequest(
            exchange="NSE",
            require_review=False,
            auto_assign_template=True,
            records=[
                # 1. Protected analyst-reviewed company
                EnrichmentRecordInput(
                    isin="INE001A01011",
                    sector="Financial Services",
                    industry="NBFC",
                    source_reference="feed-1",
                ),
                # 2. Unsupported classification
                EnrichmentRecordInput(
                    isin="INE002A01012",
                    sector="Media & Entertainment",
                    industry="Broadcasting",
                    source_reference="feed-1",
                ),
                # 3 & 4. Conflicting records in same batch for INE003A01013
                EnrichmentRecordInput(
                    isin="INE003A01013",
                    sector="Information Technology",
                    industry="IT Services",
                    source_reference="feed-1",
                ),
                EnrichmentRecordInput(
                    isin="INE003A01013",
                    sector="Financial Services",
                    industry="NBFC",
                    source_reference="feed-1",
                ),
                # 5. Legal name mismatch for INE004A01014
                EnrichmentRecordInput(
                    isin="INE004A01014",
                    legal_name="Wrong Name Limited",
                    sector="Healthcare",
                    industry="Pharma",
                    source_reference="feed-1",
                ),
                # 6. Missing sector & industry
                EnrichmentRecordInput(
                    isin="INE004A01014",
                    source_reference="feed-1",
                ),
            ],
        ),
    )
    assert batch.skipped_protected_count == 1
    assert batch.unsupported_count == 1
    assert batch.ambiguous_count == 1
    assert batch.rejected_count == 3

    # Identical repeat batch is skipped cleanly via checksum deduplication
    repeat = run_batch_enrichment(
        db,
        BatchEnrichmentRequest(
            exchange="NSE",
            require_review=False,
            auto_assign_template=True,
            records=[
                EnrichmentRecordInput(
                    isin="INE001A01011",
                    sector="Financial Services",
                    industry="NBFC",
                    source_reference="feed-1",
                ),
                EnrichmentRecordInput(
                    isin="INE002A01012",
                    sector="Media & Entertainment",
                    industry="Broadcasting",
                    source_reference="feed-1",
                ),
                EnrichmentRecordInput(
                    isin="INE003A01013",
                    sector="Information Technology",
                    industry="IT Services",
                    source_reference="feed-1",
                ),
                EnrichmentRecordInput(
                    isin="INE003A01013",
                    sector="Financial Services",
                    industry="NBFC",
                    source_reference="feed-1",
                ),
                EnrichmentRecordInput(
                    isin="INE004A01014",
                    legal_name="Wrong Name Limited",
                    sector="Healthcare",
                    industry="Pharma",
                    source_reference="feed-1",
                ),
                EnrichmentRecordInput(
                    isin="INE004A01014",
                    source_reference="feed-1",
                ),
            ],
        ),
    )
    assert repeat.duplicate_retrieval_skipped is True
    assert repeat.assigned_templates_count == 0

    # Batch history endpoints work
    hist = client.get("/api/v1/securities/enrichment/batches")
    assert hist.status_code == 200
    assert len(hist.json()) == 1
    detail = client.get(f"/api/v1/securities/enrichment/batches/{batch.batch_id}")
    assert detail.status_code == 200
    assert detail.json()["batch_id"] == str(batch.batch_id)

    # Prohibited source rejected
    prohib = DataSource(
        provider_name="Prohibited Enricher",
        source_type="REFERENCE_MASTER",
        licensing_status="prohibited",
    )
    db.add(prohib)
    db.commit()
    with pytest.raises(ValidationDomainError, match="prohibited"):
        run_batch_enrichment(
            db,
            BatchEnrichmentRequest(
                data_source_id=prohib.id,
                records=[
                    EnrichmentRecordInput(
                        isin="INE004A01014",
                        sector="Healthcare",
                        industry="Pharma",
                        source_reference="feed-2",
                    )
                ],
            ),
        )
    assert db.scalar(select(SourceRetrieval)) is not None


def test_scale_batch_120_companies_under_reasonable_latency(
    db_and_client: tuple[Session, TestClient],
) -> None:
    db, _ = db_and_client

    rows = ["SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, ISIN NUMBER"]
    records: list[EnrichmentRecordInput] = []
    for i in range(120):
        isin = f"INE900A{i:05d}"
        sym = f"SYM{i:03d}"
        name = f"Scale Test Company {i:03d} Limited"
        rows.append(f"{sym},{name},EQ,01-JAN-2020,{isin}")
        records.append(
            EnrichmentRecordInput(
                isin=isin,
                symbol=sym,
                legal_name=name,
                sector="Information Technology" if i % 2 == 0 else "Financial Services",
                industry="IT Services" if i % 2 == 0 else "NBFC",
                source_reference="scale-fixture-v1",
            )
        )

    ingest_security_master(
        db,
        SecurityMasterIngestRequest(exchange="NSE", csv_content="\n".join(rows) + "\n"),
    )

    t0 = time.perf_counter()
    report = run_batch_enrichment(
        db,
        BatchEnrichmentRequest(
            exchange="NSE",
            limit=150,
            require_review=False,
            auto_assign_template=True,
            records=records,
        ),
    )
    elapsed = time.perf_counter() - t0

    assert report.accepted_count == 120
    assert report.assigned_templates_count == 120
    assert report.rejected_count == 0
    assert elapsed < 10.0

    cov = get_classification_coverage(db)
    assert cov.total_companies == 120
    assert cov.research_ready_companies == 120
    assert cov.active_template_assignments == 120
    assert (
        len(
            db.scalars(
                select(SectorTemplateAssignment).where(SectorTemplateAssignment.is_current.is_(True))
            ).all()
        )
        == 120
    )
    assert isinstance(UUID(str(report.batch_id)), UUID)
