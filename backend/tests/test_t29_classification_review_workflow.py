"""T29 tests for the evidence-backed classification review queue and onboarding workflow."""

from collections.abc import Generator
from datetime import UTC, date, datetime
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
from app.securities.enrichment import _evaluate_company_readiness
from app.securities.ingestion import ingest_security_master
from app.securities.models import Company
from app.securities.schemas import SecurityMasterIngestRequest


@pytest.fixture()
def db_and_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[Session, TestClient], None, None]:
    db_file = tmp_path / "t29_review.db"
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


def _resolve(client: TestClient, symbol: str) -> tuple[UUID, UUID]:
    res = client.get("/api/v1/securities/search", params={"q": symbol})
    assert res.status_code == 200
    match = res.json()["matches"][0]
    return UUID(match["company_id"]), UUID(match["security_id"])


def test_t29_review_queue_filtering_search_pagination_and_legacy_gaps(
    db_and_client: tuple[Session, TestClient],
) -> None:
    """Queue surfaces pending, awaiting_review, ambiguous, unsupported, and assignment gaps."""
    db, client = db_and_client
    nse_csv = (
        "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, ISIN NUMBER\n"
        "PENDCO,Pending Holdings Limited,EQ,01-JAN-2020,INE401A01011\n"
        "WAITCO,Awaiting Review Corp,EQ,01-JAN-2020,INE402A01012\n"
        "AMBIGCO,Ambiguous Finance Tech Ltd,EQ,01-JAN-2020,INE403A01013\n"
        "UNSUPCO,Unsupported Media Ltd,EQ,01-JAN-2020,INE404A01014\n"
        "LEGCO,Legacy Pilot Co Ltd,EQ,01-JAN-2020,INE405A01015\n"
        "READYCO,Ready Operating Ltd,EQ,01-JAN-2020,INE406A01016\n"
    )
    ingest_security_master(db, SecurityMasterIngestRequest(exchange="NSE", csv_content=nse_csv))

    pend_c, _ = _resolve(client, "PENDCO")
    wait_c, _ = _resolve(client, "WAITCO")
    ambig_c, _ = _resolve(client, "AMBIGCO")
    unsup_c, _ = _resolve(client, "UNSUPCO")
    leg_c, _ = _resolve(client, "LEGCO")
    ready_c, _ = _resolve(client, "READYCO")

    # WAITCO: proposed classification awaiting review
    assert (
        client.post(
            f"/api/v1/securities/companies/{wait_c}/classification",
            json={
                "sector": "Information Technology",
                "industry": "IT Services",
                "classification_source": "external_filing",
                "source_reference": "Annual Report FY25 p.12",
                "require_review": True,
            },
        ).status_code
        == 201
    )

    # AMBIGCO: ambiguous classification
    assert (
        client.post(
            f"/api/v1/securities/companies/{ambig_c}/classification",
            json={
                "sector": "Information Technology",
                "industry": "NBFC",
                "classification_source": "external_filing",
                "source_reference": "Filing p.3",
            },
        ).status_code
        == 201
    )

    # UNSUPCO: unsupported classification
    assert (
        client.post(
            f"/api/v1/securities/companies/{unsup_c}/classification",
            json={
                "sector": "Media & Entertainment",
                "industry": "Broadcasting",
                "classification_source": "analyst_reviewed",
                "notes": "Verified media company",
            },
        ).status_code
        == 201
    )

    # LEGCO: legacy company with sector/industry but NO persisted SectorTemplateAssignment
    leg_obj = db.get(Company, leg_c)
    assert leg_obj is not None
    leg_obj.sector = "Information Technology"
    leg_obj.industry = "IT Services"
    db.commit()

    # READYCO: fully verified + assigned (should NOT appear in needs_attention)
    assert (
        client.post(
            f"/api/v1/securities/companies/{ready_c}/classification",
            json={
                "sector": "Information Technology",
                "industry": "IT Services",
                "classification_source": "analyst_reviewed",
                "effective_date": "2026-01-01",
                "auto_assign_template": True,
                "notes": "Verified IT services",
            },
        ).status_code
        == 201
    )

    # Default needs_attention filter excludes READYCO (5 companies remain)
    q_all = client.get(
        "/api/v1/securities/classification-review-queue", params={"limit": 20}
    ).json()
    assert q_all["total"] == 5
    returned_ids = {item["company_id"] for item in q_all["items"]}
    assert str(ready_c) not in returned_ids
    assert {str(pend_c), str(wait_c), str(ambig_c), str(unsup_c), str(leg_c)} == returned_ids

    # Legacy gap item carries missing_active_assignment
    leg_item = next(i for i in q_all["items"] if i["company_id"] == str(leg_c))
    assert leg_item["has_assignment_gap"] is True
    assert "missing_active_assignment" in leg_item["attention_reasons"]

    # Pagination
    p1 = client.get(
        "/api/v1/securities/classification-review-queue", params={"limit": 2, "offset": 0}
    ).json()
    p2 = client.get(
        "/api/v1/securities/classification-review-queue", params={"limit": 2, "offset": 2}
    ).json()
    assert p1["total"] == 5
    assert len(p1["items"]) == 2
    assert len(p2["items"]) == 2
    assert {i["company_id"] for i in p1["items"]}.isdisjoint({i["company_id"] for i in p2["items"]})

    # Filter checks
    for filt, expected_cid in (
        ("pending", pend_c),
        ("awaiting_review", wait_c),
        ("ambiguous", ambig_c),
        ("unsupported", unsup_c),
        ("assignment_gap", leg_c),
    ):
        resp = client.get(
            "/api/v1/securities/classification-review-queue", params={"filter": filt}
        ).json()
        cids = {i["company_id"] for i in resp["items"]}
        assert str(expected_cid) in cids

    # Search by symbol and ISIN
    by_sym = client.get(
        "/api/v1/securities/classification-review-queue", params={"q": "LEGCO", "filter": "all"}
    ).json()
    assert by_sym["total"] == 1
    assert by_sym["items"][0]["company_id"] == str(leg_c)

    by_isin = client.get(
        "/api/v1/securities/classification-review-queue",
        params={"q": "INE406A01016", "filter": "all"},
    ).json()
    assert by_isin["total"] == 1
    assert by_isin["items"][0]["company_id"] == str(ready_c)


def test_t29_evidence_provenance_batch_spoofing_and_review_lifecycle(
    db_and_client: tuple[Session, TestClient],
) -> None:
    """Enforce evidence & licensing gates on approval, prevent batch spoofing, and audit."""
    db, client = db_and_client
    nse_csv = (
        "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, ISIN NUMBER\n"
        "SPOOFCO,Spoofed Batch Co Ltd,EQ,01-JAN-2020,INE501A01011\n"
        "NOEVID,No Evidence Co Ltd,EQ,01-JAN-2020,INE502A01012\n"
        "LICBAD,Bad License Co Ltd,EQ,01-JAN-2020,INE503A01013\n"
        "RECLASS,Reclassify Co Ltd,EQ,01-JAN-2020,INE504A01014\n"
    )
    ingest_security_master(db, SecurityMasterIngestRequest(exchange="NSE", csv_content=nse_csv))
    spoof_c, _ = _resolve(client, "SPOOFCO")
    noevid_c, _ = _resolve(client, "NOEVID")
    licbad_c, _ = _resolve(client, "LICBAD")
    reclass_c, _ = _resolve(client, "RECLASS")

    # 1. Batch import claiming analyst_reviewed + require_review=False + auto_assign_template=True
    batch_resp = client.post(
        "/api/v1/securities/enrichment/batches",
        json={
            "records": [
                {
                    "symbol": "SPOOFCO",
                    "sector": "Information Technology",
                    "industry": "IT Services",
                    "classification_source": "analyst_reviewed",
                    "source_reference": "Spoofed claim",
                }
            ],
            "require_review": False,
            "auto_assign_template": True,
        },
    )
    assert batch_resp.status_code == 201
    spoof_cls = client.get(f"/api/v1/securities/companies/{spoof_c}/classification").json()
    assert spoof_cls["review_status"] == "pending_review"
    assert spoof_cls["onboarding_state"] == "classification_awaiting_review"
    assert spoof_cls["active_assignment_id"] is None

    # Direct template assignment must fail while awaiting_review
    bad_assign = client.post(
        f"/api/v1/sector-templates/companies/{spoof_c}/assign",
        json={
            "template_id": "non_financial_operating_company",
            "assignment_reason": "Trying to bypass review",
            "effective_date": "2026-01-01",
            "assigned_by": "analyst",
            "assignment_source": "manual",
        },
    )
    assert bad_assign.status_code == 422

    # 2. Approval without supporting evidence fails (NOEVID)
    no_evid_approve = client.post(
        f"/api/v1/securities/companies/{noevid_c}/classification/review",
        json={
            "decision": "approve",
            "sector": "Information Technology",
            "industry": "IT Services",
            "reviewed_by": "analyst_1",
        },
    )
    assert no_evid_approve.status_code == 422

    # 3. Prohibited / unknown licensing source blocks approval
    prohibited_src = DataSource(
        provider_name="Prohibited Source",
        source_type="OTHER",
        licensing_status="prohibited",
        is_active=True,
    )
    unknown_src = DataSource(
        provider_name="Unknown Source",
        source_type="OTHER",
        licensing_status="unknown",
        is_active=True,
    )
    db.add_all([prohibited_src, unknown_src])
    db.commit()

    for bad_src in (prohibited_src, unknown_src):
        r_bad = client.post(
            f"/api/v1/securities/companies/{licbad_c}/classification/review",
            json={
                "decision": "approve",
                "sector": "Information Technology",
                "industry": "IT Services",
                "data_source_id": str(bad_src.id),
                "source_reference": "Some ref",
                "review_notes": "Attempted approval",
            },
        )
        assert r_bad.status_code == 422

    # Prior record backed by prohibited source cannot be approved without new permitted src
    now = datetime.now(UTC)
    ret = SourceRetrieval(
        data_source_id=prohibited_src.id,
        retrieved_at=now,
        retrieval_status="succeeded",
        source_reference="prohibited:ref",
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
    db.add(
        NormalizedRecord(
            data_source_id=prohibited_src.id,
            retrieval_id=ret.id,
            raw_payload_id=rp.id,
            record_domain="company_classification",
            transformation_id="company_classification.v1",
            transformed_at=now,
            normalization_status="normalized",
            normalized_data_json={
                "company_id": str(licbad_c),
                "sector": "Information Technology",
                "industry": "IT Services",
                "classification_status": "awaiting_review",
                "review_status": "pending_review",
                "classification_source": "external_filing",
            },
        )
    )
    db.commit()
    prior_prohib = client.post(
        f"/api/v1/securities/companies/{licbad_c}/classification/review",
        json={
            "decision": "approve",
            "review_notes": "Trying to approve prohibited prior record",
        },
    )
    assert prior_prohib.status_code == 422

    # 4. Valid approval creates active assignment & preserves audit snapshot
    approve_ok = client.post(
        f"/api/v1/securities/companies/{spoof_c}/classification/review",
        json={
            "decision": "approve",
            "reviewed_by": "senior_analyst",
            "source_reference": "BSE Filing 2026-01-15",
            "review_notes": "Confirmed IT services in annual report",
            "effective_date": "2026-01-15",
            "assign_template": True,
        },
    )
    assert approve_ok.status_code == 200
    approved = approve_ok.json()
    assert approved["onboarding_state"] == "research_ready"
    assert approved["review_status"] == "analyst_reviewed"
    assert approved["active_assignment_id"] is not None
    assert approved["source_licensing_status"] == "permitted"

    # 5. Reclassification invalidates incompatible assignment, and rejection deactivates assignment
    assert (
        client.post(
            f"/api/v1/securities/companies/{reclass_c}/classification",
            json={
                "sector": "Information Technology",
                "industry": "IT Services",
                "classification_source": "analyst_reviewed",
                "effective_date": "2026-01-01",
                "auto_assign_template": True,
                "notes": "Initial IT classification",
            },
        ).status_code
        == 201
    )
    reclass_resp = client.post(
        f"/api/v1/securities/companies/{reclass_c}/classification",
        json={
            "sector": "Financial Services",
            "industry": "NBFC",
            "classification_source": "analyst_reviewed",
            "effective_date": "2026-02-01",
            "auto_assign_template": False,
            "notes": "Reclassified to NBFC",
        },
    )
    assert reclass_resp.status_code == 201
    assert reclass_resp.json()["onboarding_state"] == "template_assignment_pending"
    assert reclass_resp.json()["active_assignment_id"] is None

    # Mismatched template assignment must be rejected
    wrong_assign = client.post(
        f"/api/v1/sector-templates/companies/{reclass_c}/assign",
        json={
            "template_id": "non_financial_operating_company",
            "assignment_reason": "Wrong template",
            "effective_date": "2026-02-01",
            "assigned_by": "analyst",
            "assignment_source": "manual",
        },
    )
    assert wrong_assign.status_code == 422

    # Matching template assignment succeeds and supersedes prior assignment
    good_assign = client.post(
        f"/api/v1/sector-templates/companies/{reclass_c}/assign",
        json={
            "template_id": "lender_nbfc",
            "assignment_reason": "Matched NBFC classification",
            "effective_date": "2026-02-01",
            "assigned_by": "analyst",
            "assignment_source": "manual",
        },
    )
    assert good_assign.status_code == 201
    all_assigns = db.scalars(
        select(SectorTemplateAssignment).where(SectorTemplateAssignment.company_id == reclass_c)
    ).all()
    assert len(all_assigns) == 2
    assert sum(1 for a in all_assigns if a.is_current) == 1

    # Rejection deactivates active assignment and preserves audit record
    reject_resp = client.post(
        f"/api/v1/securities/companies/{reclass_c}/classification/review",
        json={
            "decision": "reject",
            "reviewed_by": "senior_analyst",
            "review_notes": "Insufficient evidence for NBFC reclassification",
        },
    )
    assert reject_resp.status_code == 200
    assert reject_resp.json()["onboarding_state"] == "classification_pending"
    assert reject_resp.json()["review_status"] == "rejected"
    assert reject_resp.json()["active_assignment_id"] is None

    # T28 readiness evaluator still blocks legacy company without persisted assignment
    noevid_obj = db.get(Company, noevid_c)
    assert noevid_obj is not None
    noevid_obj.sector = "Information Technology"
    noevid_obj.industry = "IT Services"
    db.commit()
    outcome, reasons = _evaluate_company_readiness(
        db,
        company=noevid_obj,
        onboarding_state="research_ready",
        template_id="non_financial_operating_company",
        blocking_reason=None,
        as_of_date=date(2026, 3, 31),
    )
    assert outcome == "blocked"
    assert any("missing_template_assignment" in r for r in reasons)


def test_t29_r1_sql_pagination_legacy_gate_and_assignment_consistency(
    db_and_client: tuple[Session, TestClient],
) -> None:
    """Verify SQL-level pagination, legacy assignment rejection, and multi/mismatched state."""
    from sqlalchemy import event, text

    from app.sector_templates.catalogue import TEMPLATE_CATALOGUE
    from app.sector_templates.service import serialize_template_definition

    db, client = db_and_client
    lines = ["SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, ISIN NUMBER"]
    for idx in range(1, 31):
        lines.append(f"PAG{idx:02d},Paginated Co {idx:02d} Ltd,EQ,01-JAN-2020,INE6{idx:02d}A01011")
    ingest_security_master(
        db, SecurityMasterIngestRequest(exchange="NSE", csv_content="\n".join(lines))
    )

    leg_c, _ = _resolve(client, "PAG01")
    mult_c, _ = _resolve(client, "PAG02")
    mism_c, _ = _resolve(client, "PAG03")

    # 1. Legacy company with sector/industry but NO persisted classification record:
    # - Cannot receive template assignment (422)
    # - Never reported as research_ready in /classification or /classification-review-queue
    leg_obj = db.get(Company, leg_c)
    assert leg_obj is not None
    leg_obj.sector = "Information Technology"
    leg_obj.industry = "IT Services"
    db.commit()

    leg_assign = client.post(
        f"/api/v1/sector-templates/companies/{leg_c}/assign",
        json={
            "template_id": "non_financial_operating_company",
            "assignment_reason": "Legacy direct assignment attempt",
            "effective_date": "2026-01-01",
            "assigned_by": "analyst",
            "assignment_source": "manual",
        },
    )
    assert leg_assign.status_code == 422

    leg_cls = client.get(f"/api/v1/securities/companies/{leg_c}/classification").json()
    assert leg_cls["onboarding_state"] == "template_assignment_pending"
    leg_q = client.get(
        "/api/v1/securities/classification-review-queue",
        params={"q": "PAG01", "filter": "needs_attention"},
    ).json()
    assert leg_q["total"] == 1
    assert leg_q["items"][0]["onboarding_state"] == "template_assignment_pending"
    assert leg_q["items"][0]["has_assignment_gap"] is True
    assert "missing_active_assignment" in leg_q["items"][0]["attention_reasons"]
    assert "legacy_classification_unreviewed" in leg_q["items"][0]["attention_reasons"]

    # 2. Mismatched active assignment: consistent between /classification and queue
    assert (
        client.post(
            f"/api/v1/securities/companies/{mism_c}/classification",
            json={
                "sector": "Information Technology",
                "industry": "IT Services",
                "classification_source": "analyst_reviewed",
                "effective_date": "2026-01-01",
                "auto_assign_template": True,
                "notes": "Verified IT services",
            },
        ).status_code
        == 201
    )
    mism_assign = db.scalars(
        select(SectorTemplateAssignment).where(SectorTemplateAssignment.company_id == mism_c)
    ).first()
    assert mism_assign is not None
    mism_assign.template_id = "lender_nbfc"
    db.commit()

    mism_cls = client.get(f"/api/v1/securities/companies/{mism_c}/classification").json()
    assert mism_cls["onboarding_state"] == "template_assignment_pending"
    mism_q = client.get(
        "/api/v1/securities/classification-review-queue",
        params={"q": "PAG03", "filter": "assignment_gap"},
    ).json()
    assert mism_q["total"] == 1
    assert mism_q["items"][0]["onboarding_state"] == "template_assignment_pending"
    assert mism_q["items"][0]["has_assignment_gap"] is True
    assert "inconsistent_assignment" in mism_q["items"][0]["attention_reasons"]

    # 3. Multiple active assignments: consistent between /classification and queue
    assert (
        client.post(
            f"/api/v1/securities/companies/{mult_c}/classification",
            json={
                "sector": "Financial Services",
                "industry": "NBFC",
                "classification_source": "analyst_reviewed",
                "effective_date": "2026-01-01",
                "auto_assign_template": True,
                "notes": "Verified NBFC",
            },
        ).status_code
        == 201
    )
    db.execute(text("DROP INDEX IF EXISTS uq_sector_template_assignments_one_current"))
    snap = serialize_template_definition(TEMPLATE_CATALOGUE["lender_nbfc"]).model_dump(mode="json")
    db.add(
        SectorTemplateAssignment(
            company_id=mult_c,
            template_id="lender_nbfc",
            template_definition_version="sector_templates.v1",
            template_revision="1.0.0",
            template_snapshot_json=snap,
            assignment_reason="Duplicate active assignment for test",
            effective_date=date(2026, 2, 1),
            assigned_by="analyst",
            assignment_source="manual",
            is_current=True,
        )
    )
    db.commit()

    mult_cls = client.get(f"/api/v1/securities/companies/{mult_c}/classification").json()
    assert mult_cls["onboarding_state"] == "template_assignment_pending"
    assert mult_cls["assignment_status"] == "unresolved"
    mult_q = client.get(
        "/api/v1/securities/classification-review-queue",
        params={"q": "PAG02", "filter": "assignment_gap"},
    ).json()
    assert mult_q["total"] == 1
    assert mult_q["items"][0]["onboarding_state"] == "template_assignment_pending"
    assert mult_q["items"][0]["assignment_status"] == "unresolved"
    assert mult_q["items"][0]["active_assignment_count"] == 2
    assert mult_q["items"][0]["has_assignment_gap"] is True
    assert "multiple_active_assignments" in mult_q["items"][0]["attention_reasons"]

    # 4. SQL query instrumentation: constant query count & SQL LIMIT/OFFSET on page of 10
    executed_sql: list[str] = []

    def _capture_sql(conn, cursor, statement, parameters, context, executemany):
        executed_sql.append(statement)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", _capture_sql)
    try:
        page1 = client.get(
            "/api/v1/securities/classification-review-queue",
            params={"filter": "all", "limit": 10, "offset": 0},
        ).json()
        page2 = client.get(
            "/api/v1/securities/classification-review-queue",
            params={"filter": "all", "limit": 10, "offset": 10},
        ).json()
    finally:
        event.remove(engine, "before_cursor_execute", _capture_sql)

    assert page1["total"] == 30
    assert len(page1["items"]) == 10
    assert len(page2["items"]) == 10
    assert {i["company_id"] for i in page1["items"]}.isdisjoint(
        {i["company_id"] for i in page2["items"]}
    )
    # Two requests total <= 16 SQL queries (constant O(1) queries per request)
    assert len(executed_sql) <= 16
    assert any("LIMIT ?" in sql.upper() and "OFFSET ?" in sql.upper() for sql in executed_sql)
