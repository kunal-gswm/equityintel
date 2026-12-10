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
                    classification_source="analyst_reviewed",
                    source_reference="feed-1",
                ),
                # 2. Unsupported classification
                EnrichmentRecordInput(
                    isin="INE002A01012",
                    sector="Media & Entertainment",
                    industry="Broadcasting",
                    classification_source="analyst_reviewed",
                    source_reference="feed-1",
                ),
                # 3 & 4. Conflicting records in same batch for INE003A01013
                EnrichmentRecordInput(
                    isin="INE003A01013",
                    sector="Information Technology",
                    industry="IT Services",
                    classification_source="analyst_reviewed",
                    source_reference="feed-1",
                ),
                EnrichmentRecordInput(
                    isin="INE003A01013",
                    sector="Financial Services",
                    industry="NBFC",
                    classification_source="analyst_reviewed",
                    source_reference="feed-1",
                ),
                # 5. Legal name mismatch for INE004A01014
                EnrichmentRecordInput(
                    isin="INE004A01014",
                    legal_name="Wrong Name Limited",
                    sector="Healthcare",
                    industry="Pharma",
                    classification_source="analyst_reviewed",
                    source_reference="feed-1",
                ),
                # 6. Missing sector & industry
                EnrichmentRecordInput(
                    isin="INE004A01014",
                    classification_source="analyst_reviewed",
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
                    classification_source="analyst_reviewed",
                    source_reference="feed-1",
                ),
                EnrichmentRecordInput(
                    isin="INE002A01012",
                    sector="Media & Entertainment",
                    industry="Broadcasting",
                    classification_source="analyst_reviewed",
                    source_reference="feed-1",
                ),
                EnrichmentRecordInput(
                    isin="INE003A01013",
                    sector="Information Technology",
                    industry="IT Services",
                    classification_source="analyst_reviewed",
                    source_reference="feed-1",
                ),
                EnrichmentRecordInput(
                    isin="INE003A01013",
                    sector="Financial Services",
                    industry="NBFC",
                    classification_source="analyst_reviewed",
                    source_reference="feed-1",
                ),
                EnrichmentRecordInput(
                    isin="INE004A01014",
                    legal_name="Wrong Name Limited",
                    sector="Healthcare",
                    industry="Pharma",
                    classification_source="analyst_reviewed",
                    source_reference="feed-1",
                ),
                EnrichmentRecordInput(
                    isin="INE004A01014",
                    classification_source="analyst_reviewed",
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
                classification_source="analyst_reviewed",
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

    assert report.awaiting_review_count == 120
    assert report.accepted_count == 0
    assert report.assigned_templates_count == 0
    assert report.rejected_count == 0
    assert elapsed < 10.0

    cov = get_classification_coverage(db)
    assert cov.total_companies == 120
    assert cov.awaiting_review == 120
    assert cov.research_ready_companies == 0
    assert cov.active_template_assignments == 0
    assert (
        len(
            db.scalars(
                select(SectorTemplateAssignment).where(SectorTemplateAssignment.is_current.is_(True))
            ).all()
        )
        == 0
    )
    assert isinstance(UUID(str(report.batch_id)), UUID)


def test_t27_r1_external_import_cannot_bypass_review_and_isolates_row_evidence(
    db_and_client: tuple[Session, TestClient],
) -> None:
    db, client = db_and_client

    csv_master = (
        "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, ISIN NUMBER\n"
        "ALPHA,Alpha Tech Limited,EQ,01-JAN-2020,INE111A01011\n"
        "BETA,Beta Finance Limited,EQ,01-JAN-2020,INE222A01012\n"
    )
    ingest_security_master(db, SecurityMasterIngestRequest(exchange="NSE", csv_content=csv_master))

    alpha_id = client.get("/api/v1/securities/search", params={"q": "ALPHA"}).json()["matches"][0][
        "company_id"
    ]
    beta_id = client.get("/api/v1/securities/search", params={"q": "BETA"}).json()["matches"][0][
        "company_id"
    ]

    # 1. Mixed-source batch rejected before any writes
    mixed_resp = client.post(
        "/api/v1/securities/enrichment/batches",
        json={
            "records": [
                {
                    "isin": "INE111A01011",
                    "sector": "Information Technology",
                    "industry": "IT Services",
                    "classification_source": "exchange_disclosure",
                    "source_reference": "ext-1",
                },
                {
                    "isin": "INE222A01012",
                    "sector": "Financial Services",
                    "industry": "NBFC",
                    "classification_source": "analyst_reviewed",
                    "source_reference": "ana-1",
                },
            ]
        },
    )
    assert mixed_resp.status_code == 422

    # 2. Unknown source licensing rejected before any writes
    unk = DataSource(
        provider_name="Unknown Batch Feed",
        source_type="REFERENCE_MASTER",
        licensing_status="unknown",
    )
    db.add(unk)
    db.commit()
    unk_resp = client.post(
        "/api/v1/securities/enrichment/batches",
        json={
            "data_source_id": str(unk.id),
            "records": [
                {
                    "isin": "INE111A01011",
                    "sector": "Information Technology",
                    "industry": "IT Services",
                    "classification_source": "exchange_disclosure",
                    "source_reference": "ext-1",
                }
            ],
        },
    )
    assert unk_resp.status_code == 422

    # 3. External CSV claiming exchange_disclosure with require_review=False & auto_assign=True
    #    MUST remain awaiting_review, assign 0 templates, and block report generation
    import_csv = (
        "ISIN,SYMBOL,SECTOR,INDUSTRY,SOURCE_CLASSIFICATION_TEXT,SOURCE_REFERENCE\n"
        "INE111A01011,ALPHA,Information Technology,IT Services,ALPHA_ONLY_ROW,csv-row-1\n"
        "INE222A01012,BETA,Financial Services,NBFC,BETA_ONLY_ROW,csv-row-2\n"
    )
    dry_resp = client.post(
        "/api/v1/securities/enrichment/batches",
        json={
            "dry_run": True,
            "require_review": False,
            "auto_assign_template": True,
            "csv_content": import_csv,
        },
    )
    assert dry_resp.status_code == 201
    assert dry_resp.json()["awaiting_review_count"] == 2
    assert dry_resp.json()["assigned_templates_count"] == 0
    assert get_classification_coverage(db).awaiting_review == 0

    imp = client.post(
        "/api/v1/securities/enrichment/batches",
        json={
            "dry_run": False,
            "require_review": False,
            "auto_assign_template": True,
            "csv_content": import_csv,
        },
    )
    assert imp.status_code == 201
    idata = imp.json()
    assert idata["accepted_count"] == 0
    assert idata["awaiting_review_count"] == 2
    assert idata["assigned_templates_count"] == 0
    assert len(idata["items"]) == idata["total_records"] == 2

    # Report generation is blocked while awaiting_review
    assert (
        client.post(
            f"/api/v1/reports/companies/{alpha_id}/generate",
            json={"as_of_date": "2026-03-31"},
        ).status_code
        == 422
    )

    # Record-level raw evidence isolation: ALPHA must see its complete submitted CSV row,
    # and must NOT see BETA's row
    alpha_cls = client.get(f"/api/v1/securities/companies/{alpha_id}/classification").json()
    beta_cls = client.get(f"/api/v1/securities/companies/{beta_id}/classification").json()
    assert alpha_cls["classification_source"] == "batch_import"
    assert alpha_cls["source_classification_text"] == "ALPHA_ONLY_ROW"
    assert alpha_cls["submitted_record"]["ISIN"] == "INE111A01011"
    assert alpha_cls["submitted_record"]["SOURCE_REFERENCE"] == "csv-row-1"
    assert "ALPHA_ONLY_ROW" in (alpha_cls["raw_reported_text"] or "")
    assert "INE111A01011" in (alpha_cls["raw_reported_text"] or "")
    assert "BETA_ONLY_ROW" not in (alpha_cls["raw_reported_text"] or "")
    assert beta_cls["submitted_record"]["ISIN"] == "INE222A01012"
    assert "BETA_ONLY_ROW" in (beta_cls["raw_reported_text"] or "")
    assert "ALPHA_ONLY_ROW" not in (beta_cls["raw_reported_text"] or "")

    # Analyst approval unlocks research_ready and report generation
    rev = client.post(
        f"/api/v1/securities/companies/{alpha_id}/classification/review",
        json={"decision": "approve", "effective_date": "2026-03-01", "assign_template": True},
    )
    assert rev.status_code == 200
    assert rev.json()["onboarding_state"] == "research_ready"
    assert (
        client.post(
            f"/api/v1/reports/companies/{alpha_id}/generate",
            json={"as_of_date": "2026-03-31"},
        ).status_code
        == 201
    )

    # Stale/mismatched active assignment is never counted as research_ready in coverage
    from datetime import date

    db.add(
        SectorTemplateAssignment(
            company_id=UUID(beta_id),
            template_id="non_financial_operating_company",  # mismatches BETA's NBFC
            template_definition_version="sector_templates.v1",
            template_revision="1.0.0",
            template_snapshot_json={},
            assignment_reason="stale test",
            effective_date=date(2026, 1, 1),
            assigned_by="test",
            assignment_source="manual",
            is_current=True,
        )
    )
    db.commit()
    cov = get_classification_coverage(db)
    assert cov.active_template_assignments == 2
    assert cov.valid_template_assignments == 1
    assert cov.research_ready_companies == 1


def test_t27_r2_analyst_label_in_batch_requires_review_and_dry_run_is_readonly(
    db_and_client: tuple[Session, TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db, client = db_and_client
    from app.provenance.models import NormalizedRecord, RawPayload
    from app.securities.models import Company

    csv_master = (
        "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, ISIN NUMBER\n"
        "GAMMA,Gamma Motors Limited,EQ,01-JAN-2020,INE333A01013\n"
    )
    ingest_security_master(db, SecurityMasterIngestRequest(exchange="NSE", csv_content=csv_master))
    gamma_id = client.get("/api/v1/securities/search", params={"q": "GAMMA"}).json()["matches"][0][
        "company_id"
    ]

    # Snapshot DB counts before dry-run (including unregistered DataSource)
    before_sources = len(db.scalars(select(DataSource)).all())
    before_retrievals = len(db.scalars(select(SourceRetrieval)).all())
    before_payloads = len(db.scalars(select(RawPayload)).all())
    before_norms = len(db.scalars(select(NormalizedRecord)).all())
    before_assigns = len(db.scalars(select(SectorTemplateAssignment)).all())

    commit_calls = 0
    orig_commit = db.commit

    def _spy_commit() -> None:
        nonlocal commit_calls
        commit_calls += 1
        orig_commit()

    monkeypatch.setattr(db, "commit", _spy_commit)

    dry_report = run_batch_enrichment(
        db,
        BatchEnrichmentRequest(
            dry_run=True,
            require_review=False,
            auto_assign_template=True,
            records=[
                EnrichmentRecordInput(
                    isin="INE333A01013",
                    sector="Industrials",
                    industry="Manufacturing",
                    classification_source="analyst_reviewed",
                    source_reference="batch-analyst-label",
                )
            ],
        ),
    )
    assert dry_report.dry_run is True
    assert dry_report.data_source_id is None
    assert dry_report.awaiting_review_count == 1
    assert dry_report.accepted_count == 0
    assert dry_report.assigned_templates_count == 0
    assert commit_calls == 0

    assert len(db.scalars(select(DataSource)).all()) == before_sources
    assert len(db.scalars(select(SourceRetrieval)).all()) == before_retrievals
    assert len(db.scalars(select(RawPayload)).all()) == before_payloads
    assert len(db.scalars(select(NormalizedRecord)).all()) == before_norms
    assert len(db.scalars(select(SectorTemplateAssignment)).all()) == before_assigns
    gamma_co = db.get(Company, UUID(gamma_id))
    assert gamma_co is not None and gamma_co.sector is None and gamma_co.industry is None

    # Actual JSON batch with classification_source="analyst_reviewed", require_review=False,
    # auto_assign_template=True STILL enters awaiting_review and creates 0 assignments
    persisted = client.post(
        "/api/v1/securities/enrichment/batches",
        json={
            "dry_run": False,
            "require_review": False,
            "auto_assign_template": True,
            "records": [
                {
                    "isin": "INE333A01013",
                    "sector": "Industrials",
                    "industry": "Manufacturing",
                    "classification_source": "analyst_reviewed",
                    "source_reference": "batch-analyst-label",
                }
            ],
        },
    )
    assert persisted.status_code == 201
    pdata = persisted.json()
    assert pdata["accepted_count"] == 0
    assert pdata["awaiting_review_count"] == 1
    assert pdata["assigned_templates_count"] == 0
    assert len(db.scalars(select(SectorTemplateAssignment)).all()) == 0

    # Report generation blocked until explicit analyst review
    assert (
        client.post(
            f"/api/v1/reports/companies/{gamma_id}/generate",
            json={"as_of_date": "2026-03-31"},
        ).status_code
        == 422
    )

    # JSON submitted_record is preserved accurately on NormalizedRecord and batch source
    # is NOT attributed to Analyst Reviewed Classification
    from app.securities.enrichment import BATCH_IMPORT_SOURCE_NAME

    norm_rec = db.scalars(
        select(NormalizedRecord).where(NormalizedRecord.record_domain == "company_classification")
    ).first()
    assert norm_rec is not None
    batch_source = db.get(DataSource, norm_rec.data_source_id)
    assert batch_source is not None
    assert batch_source.provider_name == BATCH_IMPORT_SOURCE_NAME
    assert norm_rec.normalized_data_json["classification_source"] == "batch_import"
    assert norm_rec.normalized_data_json["submitted_classification_source"] == "analyst_reviewed"
    assert norm_rec.normalized_data_json["source_input_format"] == "json"
    assert norm_rec.normalized_data_json["submitted_record"]["isin"] == "INE333A01013"
    assert norm_rec.normalized_data_json["review_status"] == "pending_review"

    # Incompatible data_source_id (e.g. MARKET_DATA or Analyst Reviewed Classification)
    # is rejected before any persistent writes
    incompat_src = DataSource(
        provider_name="Incompatible Market Feed",
        source_type="MARKET_DATA",
        licensing_status="permitted",
    )
    db.add(incompat_src)
    db.commit()
    incompat_resp = client.post(
        "/api/v1/securities/enrichment/batches",
        json={
            "data_source_id": str(incompat_src.id),
            "records": [
                {
                    "isin": "INE333A01013",
                    "sector": "Industrials",
                    "industry": "Manufacturing",
                    "classification_source": "exchange_disclosure",
                    "source_reference": "incompat",
                }
            ],
        },
    )
    assert incompat_resp.status_code == 422

    # Explicit analyst review records reviewer and creates matching assignment
    approved_gamma = client.post(
        f"/api/v1/securities/companies/{gamma_id}/classification/review",
        json={
            "decision": "approve",
            "reviewed_by": "senior_analyst",
            "effective_date": "2026-03-01",
            "assign_template": True,
        },
    )
    assert approved_gamma.status_code == 200
    assert approved_gamma.json()["reviewed_by"] == "senior_analyst"
    assert approved_gamma.json()["classification_source"] == "analyst_reviewed"
    assert approved_gamma.json()["onboarding_state"] == "research_ready"
    assert approved_gamma.json()["applicable_template_id"] == "non_financial_operating_company"


def test_t27_r4_batch_datasource_identity_enforcement(
    db_and_client: tuple[Session, TestClient],
) -> None:
    db, client = db_and_client
    from app.provenance.models import NormalizedRecord, RawPayload
    from app.securities.classification import (
        ANALYST_CLASSIFICATION_SOURCE,
        DISCLOSURE_CLASSIFICATION_SOURCE,
    )
    from app.securities.enrichment import BATCH_IMPORT_SOURCE_NAME
    from app.securities.models import Company

    csv_master = (
        "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, ISIN NUMBER\n"
        "DELTA,Delta Power Limited,EQ,01-JAN-2020,INE444A01014\n"
    )
    ingest_security_master(db, SecurityMasterIngestRequest(exchange="NSE", csv_content=csv_master))
    delta_id = client.get("/api/v1/securities/search", params={"q": "DELTA"}).json()["matches"][0][
        "company_id"
    ]

    # Pre-register incompatible sources
    official_src = DataSource(
        provider_name=DISCLOSURE_CLASSIFICATION_SOURCE,
        source_type="REFERENCE_MASTER",
        licensing_status="restricted",
    )
    analyst_src = DataSource(
        provider_name=ANALYST_CLASSIFICATION_SOURCE,
        source_type="REFERENCE_MASTER",
        licensing_status="permitted",
    )
    unrelated_ref = DataSource(
        provider_name="Unrelated Reference Master",
        source_type="REFERENCE_MASTER",
        licensing_status="permitted",
    )
    market_src = DataSource(
        provider_name="Unrelated Market Data",
        source_type="MARKET_DATA",
        licensing_status="permitted",
    )
    db.add_all([official_src, analyst_src, unrelated_ref, market_src])
    db.commit()

    before_retrievals = len(db.scalars(select(SourceRetrieval)).all())
    before_payloads = len(db.scalars(select(RawPayload)).all())
    before_norms = len(db.scalars(select(NormalizedRecord)).all())

    for bad_src in (official_src, analyst_src, unrelated_ref, market_src):
        resp = client.post(
            "/api/v1/securities/enrichment/batches",
            json={
                "data_source_id": str(bad_src.id),
                "records": [
                    {
                        "isin": "INE444A01014",
                        "sector": "Utilities",
                        "industry": "Power",
                        "classification_source": "exchange_disclosure",
                        "source_reference": "bad-source-test",
                    }
                ],
            },
        )
        assert resp.status_code == 422

    # No retrievals, payloads, normalized records, or company edits occurred
    assert len(db.scalars(select(SourceRetrieval)).all()) == before_retrievals
    assert len(db.scalars(select(RawPayload)).all()) == before_payloads
    assert len(db.scalars(select(NormalizedRecord)).all()) == before_norms
    delta_co = db.get(Company, UUID(delta_id))
    assert delta_co is not None and delta_co.sector is None

    # Omitting data_source_id uses/creates BATCH_IMPORT_SOURCE_NAME
    ok1 = client.post(
        "/api/v1/securities/enrichment/batches",
        json={
            "records": [
                {
                    "isin": "INE444A01014",
                    "sector": "Utilities",
                    "industry": "Power",
                    "classification_source": "exchange_disclosure",
                    "source_reference": "batch-1",
                }
            ]
        },
    )
    assert ok1.status_code == 201
    batch_src_id = ok1.json()["data_source_id"]
    batch_src = db.get(DataSource, UUID(batch_src_id))
    assert batch_src is not None and batch_src.provider_name == BATCH_IMPORT_SOURCE_NAME

    # Supplying exact batch-import DataSource ID succeeds
    ok2 = client.post(
        "/api/v1/securities/enrichment/batches",
        json={
            "data_source_id": batch_src_id,
            "records": [
                {
                    "isin": "INE444A01014",
                    "sector": "Utilities",
                    "industry": "Power",
                    "classification_source": "exchange_disclosure",
                    "source_reference": "batch-2",
                }
            ],
        },
    )
    assert ok2.status_code == 201
    assert ok2.json()["data_source_id"] == batch_src_id


