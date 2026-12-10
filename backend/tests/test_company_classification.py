"""Tests for T26 company classification, provenance, review, and template onboarding."""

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
from app.provenance.models import DataSource, NormalizedRecord, RawPayload, SourceRetrieval
from app.sector_templates.models import SectorTemplateAssignment
from app.securities.ingestion import ingest_security_master
from app.securities.schemas import SecurityMasterIngestRequest


@pytest.fixture()
def db_and_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[Session, TestClient], None, None]:
    db_file = tmp_path / "t26_classification.db"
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


def test_irfc_onboarding_workflow_and_report_gating(
    db_and_client: tuple[Session, TestClient],
) -> None:
    db, client = db_and_client

    irfc_csv = (
        "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, "
        "MARKET LOT, ISIN NUMBER, FACE VALUE\n"
        "IRFC,Indian Railway Finance Corporation Limited,EQ,29-JAN-2021,10,1,INE053F01010,10\n"
    )
    ingest_security_master(
        db,
        SecurityMasterIngestRequest(exchange="NSE", csv_content=irfc_csv),
    )

    search = client.get("/api/v1/securities/search", params={"q": "IRFC"})
    assert search.status_code == 200
    match = search.json()["matches"][0]
    company_id = match["company_id"]
    security_id = match["security_id"]

    # Initially missing sector/industry -> classification_pending & report generation 422
    cls_pending = client.get(f"/api/v1/securities/companies/{company_id}/classification")
    assert cls_pending.status_code == 200
    pdata = cls_pending.json()
    assert pdata["classification_status"] == "pending"
    assert pdata["onboarding_state"] == "classification_pending"
    assert pdata["applicable_template_id"] is None

    blocked_report = client.post(
        f"/api/v1/reports/companies/{company_id}/generate",
        json={"as_of_date": "2026-03-31", "security_id": security_id},
    )
    assert blocked_report.status_code == 422
    assert "No active template assignment" in blocked_report.json()["detail"]

    # Enrich from official RBI NBFC-IFC / exchange classification requiring review
    enriched = client.post(
        f"/api/v1/securities/companies/{company_id}/classification",
        json={
            "sector": "Financial Services",
            "industry": "NBFC",
            "classification_source": "exchange_disclosure",
            "source_reference": "RBI NBFC-IFC / NSE Financial Services classification",
            "raw_reported_text": "Sector: Financial Services | Industry: NBFC (NBFC-IFC)",
            "effective_date": "2026-03-01",
            "require_review": True,
        },
    )
    assert enriched.status_code == 201
    edata = enriched.json()
    assert edata["classification_status"] == "awaiting_review"
    assert edata["review_status"] == "pending_review"
    assert edata["onboarding_state"] == "classification_awaiting_review"
    assert edata["applicable_template_id"] == "lender_nbfc"
    assert edata["retrieval_id"] is not None
    assert edata["raw_payload_id"] is not None
    assert edata["normalized_record_id"] is not None

    # Approve review and assign lender_nbfc template
    reviewed = client.post(
        f"/api/v1/securities/companies/{company_id}/classification/review",
        json={
            "decision": "approve",
            "reviewed_by": "analyst_1",
            "review_notes": "Confirmed RBI NBFC-IFC / NBFC-UL registration",
            "effective_date": "2026-03-01",
            "assign_template": True,
        },
    )
    assert reviewed.status_code == 200
    rdata = reviewed.json()
    assert rdata["classification_status"] == "verified"
    assert rdata["review_status"] == "analyst_reviewed"
    assert rdata["onboarding_state"] == "research_ready"
    assert rdata["applicable_template_id"] == "lender_nbfc"
    assert rdata["assignment_status"] == "assigned"
    assert rdata["active_assignment_id"] is not None

    # Report generation now succeeds (201) without missing-template 422,
    # while transparently reporting missing financial/market inputs
    report = client.post(
        f"/api/v1/reports/companies/{company_id}/generate",
        json={"as_of_date": "2026-03-31", "security_id": security_id},
    )
    assert report.status_code == 201
    rep_json = report.json()
    assert rep_json["template_id"] == "lender_nbfc"
    assert "financial_period" in rep_json["missing_data_json"]


def test_classification_states_provenance_idempotency_and_reclassification(
    db_and_client: tuple[Session, TestClient],
) -> None:
    db, client = db_and_client

    # Unsupported classification
    c1 = client.post(
        "/api/v1/securities/companies",
        json={"legal_name": "Media Co Ltd", "common_name": "MediaCo"},
    ).json()["id"]
    unsup = client.post(
        f"/api/v1/securities/companies/{c1}/classification",
        json={
            "sector": "Media & Entertainment",
            "industry": "Broadcasting",
            "classification_source": "analyst_reviewed",
            "auto_assign_template": True,
        },
    )
    assert unsup.status_code == 201
    udata = unsup.json()
    assert udata["classification_status"] == "unsupported"
    assert udata["onboarding_state"] == "unsupported_classification"
    assert udata["active_assignment_id"] is None

    # Ambiguous classification (sector & industry map to different templates)
    c2 = client.post(
        "/api/v1/securities/companies",
        json={"legal_name": "Hybrid Corp Ltd", "common_name": "HybridCorp"},
    ).json()["id"]
    ambig = client.post(
        f"/api/v1/securities/companies/{c2}/classification",
        json={
            "sector": "Information Technology",
            "industry": "NBFC",
            "classification_source": "external_filing",
            "source_reference": "Annual Report Note 1",
        },
    )
    assert ambig.status_code == 201
    adata = ambig.json()
    assert adata["classification_status"] == "ambiguous"
    assert adata["onboarding_state"] == "classification_awaiting_review"

    # Cannot approve while still ambiguous
    bad_approve = client.post(
        f"/api/v1/securities/companies/{c2}/classification/review",
        json={"decision": "approve"},
    )
    assert bad_approve.status_code == 422

    # Approving with explicit unambiguous sector/industry assigns template
    good_approve = client.post(
        f"/api/v1/securities/companies/{c2}/classification/review",
        json={
            "decision": "approve",
            "sector": "Information Technology",
            "industry": "IT Services",
            "effective_date": "2026-01-01",
            "assign_template": True,
        },
    )
    assert good_approve.status_code == 200
    assert good_approve.json()["applicable_template_id"] == "non_financial_operating_company"
    assert good_approve.json()["onboarding_state"] == "research_ready"

    # Idempotent re-upsert with same template does not create duplicate active assignments
    client.post(
        f"/api/v1/securities/companies/{c2}/classification",
        json={
            "sector": "Information Technology",
            "industry": "IT Services",
            "classification_source": "analyst_reviewed",
            "effective_date": "2026-01-02",
            "auto_assign_template": True,
        },
    )
    assigns_before = db.scalars(
        select(SectorTemplateAssignment).where(
            SectorTemplateAssignment.company_id == UUID(c2)
        )
    ).all()
    assert len(assigns_before) == 1

    # Reclassification to lender_nbfc preserves assignment history (1 current, 1 historical)
    reclass = client.post(
        f"/api/v1/securities/companies/{c2}/classification",
        json={
            "sector": "Financial Services",
            "industry": "NBFC",
            "classification_source": "analyst_reviewed",
            "effective_date": "2026-02-01",
            "auto_assign_template": True,
        },
    )
    assert reclass.status_code == 201
    assert reclass.json()["applicable_template_id"] == "lender_nbfc"
    db.expire_all()
    assigns_after = db.scalars(
        select(SectorTemplateAssignment).where(
            SectorTemplateAssignment.company_id == UUID(c2)
        )
    ).all()
    assert len(assigns_after) == 2
    assert sum(1 for a in assigns_after if a.is_current) == 1

    # Provenance trail exists
    assert db.scalar(select(SourceRetrieval)) is not None
    assert db.scalar(select(RawPayload)) is not None
    assert db.scalar(select(NormalizedRecord)) is not None


def test_pilot_companies_infosys_and_ireda_preserve_onboarding_and_licensing(
    db_and_client: tuple[Session, TestClient],
) -> None:
    db, client = db_and_client

    infy_id = client.post(
        "/api/v1/securities/companies",
        json={
            "legal_name": "Infosys Limited",
            "common_name": "Infosys",
            "sector": "Information Technology",
            "industry": "IT Services",
        },
    ).json()["id"]
    ireda_id = client.post(
        "/api/v1/securities/companies",
        json={
            "legal_name": "Indian Renewable Energy Development Agency Limited",
            "common_name": "IREDA",
            "sector": "Financial Services",
            "industry": "NBFC",
        },
    ).json()["id"]

    infy_cls = client.get(f"/api/v1/securities/companies/{infy_id}/classification").json()
    assert infy_cls["classification_status"] == "verified"
    assert infy_cls["applicable_template_id"] == "non_financial_operating_company"
    assert infy_cls["onboarding_state"] == "template_assignment_pending"

    ireda_cls = client.get(f"/api/v1/securities/companies/{ireda_id}/classification").json()
    assert ireda_cls["classification_status"] == "verified"
    assert ireda_cls["applicable_template_id"] == "lender_nbfc"
    assert ireda_cls["onboarding_state"] == "template_assignment_pending"

    # Unknown and prohibited data sources are rejected for classification
    unknown_src = DataSource(
        provider_name="Unreviewed Sector Feed",
        source_type="REFERENCE_MASTER",
        licensing_status="unknown",
    )
    db.add(unknown_src)
    db.commit()
    bad_src_resp = client.post(
        f"/api/v1/securities/companies/{infy_id}/classification",
        json={
            "sector": "Information Technology",
            "industry": "IT Services",
            "classification_source": "external_filing",
            "source_reference": "feed",
            "data_source_id": str(unknown_src.id),
        },
    )
    assert bad_src_resp.status_code == 422


def test_rejection_unsupported_and_awaiting_review_block_stale_assignments(
    db_and_client: tuple[Session, TestClient],
) -> None:
    db, client = db_and_client

    # Test A: Rejection after assignment
    c_rej = client.post(
        "/api/v1/securities/companies",
        json={"legal_name": "Rejection Test Ltd", "common_name": "RejTest"},
    ).json()["id"]
    assigned = client.post(
        f"/api/v1/securities/companies/{c_rej}/classification",
        json={
            "sector": "Information Technology",
            "industry": "IT Services",
            "classification_source": "analyst_reviewed",
            "effective_date": "2026-01-01",
            "auto_assign_template": True,
        },
    )
    assert assigned.status_code == 201
    assert assigned.json()["onboarding_state"] == "research_ready"

    rejected = client.post(
        f"/api/v1/securities/companies/{c_rej}/classification/review",
        json={"decision": "reject", "review_notes": "Incorrect initial sector"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["onboarding_state"] == "classification_pending"
    assert rejected.json()["active_assignment_id"] is None

    db.expire_all()
    hist_rej = db.scalars(
        select(SectorTemplateAssignment).where(
            SectorTemplateAssignment.company_id == UUID(c_rej)
        )
    ).all()
    assert len(hist_rej) == 1
    assert hist_rej[0].is_current is False

    rep_rej = client.post(
        f"/api/v1/reports/companies/{c_rej}/generate",
        json={"as_of_date": "2026-03-31"},
    )
    assert rep_rej.status_code == 422

    # Test B: Unsupported reclassification after assignment
    c_unsup = client.post(
        "/api/v1/securities/companies",
        json={"legal_name": "Unsupported Reclass Ltd", "common_name": "UnsupReclass"},
    ).json()["id"]
    client.post(
        f"/api/v1/securities/companies/{c_unsup}/classification",
        json={
            "sector": "Information Technology",
            "industry": "IT Services",
            "classification_source": "analyst_reviewed",
            "effective_date": "2026-01-01",
            "auto_assign_template": True,
        },
    )
    moved_unsup = client.post(
        f"/api/v1/securities/companies/{c_unsup}/classification",
        json={
            "sector": "Media & Entertainment",
            "industry": "Broadcasting",
            "classification_source": "analyst_reviewed",
            "effective_date": "2026-02-01",
            "auto_assign_template": True,
        },
    )
    assert moved_unsup.status_code == 201
    assert moved_unsup.json()["onboarding_state"] == "unsupported_classification"
    assert moved_unsup.json()["active_assignment_id"] is None
    db.expire_all()
    hist_unsup = db.scalars(
        select(SectorTemplateAssignment).where(
            SectorTemplateAssignment.company_id == UUID(c_unsup)
        )
    ).all()
    assert len(hist_unsup) == 1
    assert hist_unsup[0].is_current is False
    assert (
        client.post(
            f"/api/v1/reports/companies/{c_unsup}/generate",
            json={"as_of_date": "2026-03-31"},
        ).status_code
        == 422
    )

    # Test C: Awaiting review after assignment
    c_rev = client.post(
        "/api/v1/securities/companies",
        json={"legal_name": "Awaiting Review Ltd", "common_name": "AwaitRev"},
    ).json()["id"]
    client.post(
        f"/api/v1/securities/companies/{c_rev}/classification",
        json={
            "sector": "Information Technology",
            "industry": "IT Services",
            "classification_source": "analyst_reviewed",
            "effective_date": "2026-01-01",
            "auto_assign_template": True,
        },
    )
    awaiting = client.post(
        f"/api/v1/securities/companies/{c_rev}/classification",
        json={
            "sector": "Financial Services",
            "industry": "NBFC",
            "classification_source": "exchange_disclosure",
            "source_reference": "Exchange filing",
            "effective_date": "2026-02-01",
            "require_review": True,
        },
    )
    assert awaiting.status_code == 201
    assert awaiting.json()["onboarding_state"] == "classification_awaiting_review"
    assert awaiting.json()["active_assignment_id"] is None
    assert (
        client.post(
            f"/api/v1/reports/companies/{c_rev}/generate",
            json={"as_of_date": "2026-03-31"},
        ).status_code
        == 422
    )
    approved = client.post(
        f"/api/v1/securities/companies/{c_rev}/classification/review",
        json={
            "decision": "approve",
            "effective_date": "2026-02-01",
            "assign_template": True,
        },
    )
    assert approved.status_code == 200
    assert approved.json()["onboarding_state"] == "research_ready"
    assert approved.json()["applicable_template_id"] == "lender_nbfc"
    assert (
        client.post(
            f"/api/v1/reports/companies/{c_rev}/generate",
            json={"as_of_date": "2026-03-31"},
        ).status_code
        == 201
    )

    # Test D: Valid reclassification without immediate auto-assign gates until assigned
    c_val = client.post(
        "/api/v1/securities/companies",
        json={"legal_name": "Valid Reclass Ltd", "common_name": "ValidReclass"},
    ).json()["id"]
    client.post(
        f"/api/v1/securities/companies/{c_val}/classification",
        json={
            "sector": "Information Technology",
            "industry": "IT Services",
            "classification_source": "analyst_reviewed",
            "effective_date": "2026-01-01",
            "auto_assign_template": True,
        },
    )
    reclass_pending_assign = client.post(
        f"/api/v1/securities/companies/{c_val}/classification",
        json={
            "sector": "Financial Services",
            "industry": "NBFC",
            "classification_source": "analyst_reviewed",
            "effective_date": "2026-02-01",
            "auto_assign_template": False,
        },
    )
    assert reclass_pending_assign.status_code == 201
    assert reclass_pending_assign.json()["onboarding_state"] == "template_assignment_pending"
    assert reclass_pending_assign.json()["active_assignment_id"] is None
    blocked_before_assign = client.post(
        f"/api/v1/reports/companies/{c_val}/generate",
        json={"as_of_date": "2026-03-31"},
    )
    assert blocked_before_assign.status_code == 422

    assign_new = client.post(
        f"/api/v1/sector-templates/companies/{c_val}/assign",
        json={
            "template_id": "lender_nbfc",
            "assignment_reason": "Reclassified to lender/NBFC",
            "effective_date": "2026-02-01",
            "assignment_source": "manual",
        },
    )
    assert assign_new.status_code == 201
    db.expire_all()
    hist_val = db.scalars(
        select(SectorTemplateAssignment).where(
            SectorTemplateAssignment.company_id == UUID(c_val)
        )
    ).all()
    assert len(hist_val) == 2
    assert sum(1 for a in hist_val if a.is_current) == 1
    final_cls = client.get(f"/api/v1/securities/companies/{c_val}/classification").json()
    assert final_cls["onboarding_state"] == "research_ready"
    assert final_cls["applicable_template_id"] == "lender_nbfc"
    rep_after_assign = client.post(
        f"/api/v1/reports/companies/{c_val}/generate",
        json={"as_of_date": "2026-03-31"},
    )
    assert rep_after_assign.status_code == 201
    assert rep_after_assign.json()["template_id"] == "lender_nbfc"

