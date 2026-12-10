"""Company classification, provenance, review, and template-onboarding services."""

import json
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.provenance.models import DataSource, NormalizedRecord, RawPayload, SourceRetrieval
from app.provenance.service import compute_sha256
from app.sector_templates.catalogue import EXACT_CLASSIFICATION_MAP, TEMPLATE_CATALOGUE
from app.sector_templates.models import SectorTemplateAssignment
from app.sector_templates.schemas import SectorTemplateAssignRequest
from app.sector_templates.service import assign_sector_template, get_current_assignment
from app.securities.models import Company
from app.securities.schemas import (
    AssignmentStatus,
    ClassificationReviewStatus,
    ClassificationSourceKind,
    ClassificationStatus,
    CompanyClassificationRead,
    CompanyClassificationReviewRequest,
    CompanyClassificationUpsertRequest,
    OnboardingState,
)
from app.securities.service import NotFoundError, ValidationDomainError

ANALYST_CLASSIFICATION_SOURCE = "Analyst Reviewed Classification"
DISCLOSURE_CLASSIFICATION_SOURCE = "Official Company / Exchange Classification Disclosure"


def _normalize_key(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().lower().replace(" ", "_").replace("-", "_")
    return cleaned or None


def _match_exact_templates(sector: str | None, industry: str | None) -> tuple[str | None, bool]:
    """Return (matched_template_id, is_ambiguous) using exact catalogue keys only."""
    candidates: set[str] = set()
    for raw_val in (sector, industry):
        key = _normalize_key(raw_val)
        if key and key in EXACT_CLASSIFICATION_MAP:
            candidates.add(EXACT_CLASSIFICATION_MAP[key])
    if len(candidates) == 1:
        return next(iter(candidates)), False
    if len(candidates) > 1:
        return None, True
    return None, False


def _validate_source_licensing(source: DataSource) -> None:
    if source.licensing_status == "prohibited":
        raise ValidationDomainError(
            f"cannot use prohibited source '{source.provider_name}' for company classification"
        )
    if source.licensing_status == "unknown":
        raise ValidationDomainError(
            f"cannot use unreviewed source '{source.provider_name}' (licensing_status='unknown')"
        )


def _get_or_create_classification_source(
    db: Session,
    *,
    classification_source: str,
    data_source_id: UUID | None,
) -> DataSource:
    if data_source_id is not None:
        source = db.get(DataSource, data_source_id)
        if source is None:
            raise NotFoundError(f"data_source {data_source_id} not found")
        _validate_source_licensing(source)
        return source

    is_analyst = classification_source == "analyst_reviewed"
    provider_name = (
        ANALYST_CLASSIFICATION_SOURCE if is_analyst else DISCLOSURE_CLASSIFICATION_SOURCE
    )
    existing = db.scalars(
        select(DataSource).where(DataSource.provider_name == provider_name)
    ).first()
    if existing is not None:
        _validate_source_licensing(existing)
        return existing

    source = DataSource(
        provider_name=provider_name,
        source_type="REFERENCE_MASTER",
        licensing_status="permitted" if is_analyst else "restricted",
        terms_reference=(
            "Internal analyst-reviewed classification record."
            if is_analyst
            else "Official company/exchange disclosure; verify redistribution terms."
        ),
        description="Source registry entry for company sector/industry classification.",
        is_active=True,
    )
    db.add(source)
    db.commit()
    db.refresh(source)
    return source


def _latest_classification_record(
    db: Session, company_id: UUID
) -> NormalizedRecord | None:
    stmt = (
        select(NormalizedRecord)
        .where(
            NormalizedRecord.record_domain == "company_classification",
            NormalizedRecord.transformation_id == "company_classification.v1",
        )
        .order_by(NormalizedRecord.transformed_at.desc(), NormalizedRecord.created_at.desc())
    )
    for rec in db.scalars(stmt).all():
        data = rec.normalized_data_json or {}
        if data.get("company_id") == str(company_id):
            return rec
    return None


def _build_classification_read(
    db: Session,
    company: Company,
    latest_rec: NormalizedRecord | None,
    active_assignment: SectorTemplateAssignment | None,
) -> CompanyClassificationRead:
    data: dict[str, Any] = latest_rec.normalized_data_json if latest_rec else {}
    matched_id, is_ambiguous = _match_exact_templates(company.sector, company.industry)

    if latest_rec is not None:
        cls_status: ClassificationStatus = data.get("classification_status", "pending")
        review_status: ClassificationReviewStatus = data.get("review_status", "not_required")
        cls_source: ClassificationSourceKind | None = data.get("classification_source")
        raw_eff = data.get("effective_date")
        eff_date = date.fromisoformat(raw_eff) if isinstance(raw_eff, str) else None
        reviewed_by = data.get("reviewed_by")
        review_notes = data.get("review_notes")
        retrieval = db.get(SourceRetrieval, latest_rec.retrieval_id)
        source_ref = retrieval.source_reference if retrieval else None
        retrieved_at = retrieval.retrieved_at if retrieval else None
        data_source_id = latest_rec.data_source_id
        retrieval_id = latest_rec.retrieval_id
        raw_payload_id = latest_rec.raw_payload_id
        if isinstance(data.get("source_row_raw"), str):
            raw_reported_text = data["source_row_raw"]
        elif data.get("batch_id") is not None:
            raw_reported_text = data.get("review_notes")
        else:
            raw_payload_obj = db.get(RawPayload, raw_payload_id) if raw_payload_id else None
            raw_reported_text = raw_payload_obj.raw_content if raw_payload_obj else None
        submitted_record = (
            data.get("submitted_record")
            if isinstance(data.get("submitted_record"), dict)
            else None
        )
        source_classification_text = (
            data.get("source_classification_text")
            if isinstance(data.get("source_classification_text"), str)
            else None
        )
        norm_id = latest_rec.id
    else:
        source_ref = None
        retrieved_at = None
        data_source_id = None
        retrieval_id = None
        raw_payload_id = None
        raw_reported_text = None
        submitted_record = None
        source_classification_text = None
        norm_id = None
        reviewed_by = None
        review_notes = None
        eff_date = None
        if not company.sector and not company.industry:
            cls_status = "pending"
            review_status = "pending_review"
            cls_source = None
        elif is_ambiguous:
            cls_status = "ambiguous"
            review_status = "pending_review"
            cls_source = "legacy_company_record"
        elif matched_id is not None:
            cls_status = "verified"
            review_status = "not_required"
            cls_source = "legacy_company_record"
        else:
            cls_status = "unsupported"
            review_status = "pending_review"
            cls_source = "legacy_company_record"

    applicable_id = active_assignment.template_id if active_assignment else matched_id
    applicable_name = (
        TEMPLATE_CATALOGUE[applicable_id].name
        if applicable_id and applicable_id in TEMPLATE_CATALOGUE
        else None
    )

    if active_assignment is not None:
        assignment_status: AssignmentStatus = "assigned"
    elif matched_id is not None:
        assignment_status = "exact_classification_match"
    elif cls_status in {"pending", "awaiting_review"}:
        assignment_status = "unassigned"
    else:
        assignment_status = "unresolved"

    blocking_reason: str | None = None
    is_review_ok = review_status in {"not_required", "analyst_reviewed"}
    is_verified_match = (
        cls_status == "verified"
        and is_review_ok
        and not is_ambiguous
        and matched_id is not None
    )
    has_matching_assignment = (
        active_assignment is not None
        and matched_id is not None
        and active_assignment.template_id == matched_id
    )

    if is_verified_match and (has_matching_assignment or latest_rec is None):
        onboarding_state: OnboardingState = "research_ready"
    elif cls_status == "pending":
        onboarding_state = "classification_pending"
        blocking_reason = (
            "Company sector and industry are missing or rejected; enrich or review "
            "classification before assigning a sector template."
            if review_status == "rejected"
            else "Company sector and industry are missing; enrich or review classification before "
            "assigning a sector template."
        )
    elif cls_status in {"awaiting_review", "ambiguous"} or review_status == "pending_review":
        onboarding_state = "classification_awaiting_review"
        blocking_reason = (
            "Company sector and industry map to conflicting templates and require explicit review."
            if is_ambiguous
            else "Company classification is awaiting analyst review before research activation."
        )
    elif cls_status == "unsupported" or matched_id is None:
        onboarding_state = "unsupported_classification"
        blocking_reason = (
            f"Classification (sector={company.sector!r}, industry={company.industry!r}) does not "
            "match a supported sector template."
        )
    else:
        onboarding_state = "template_assignment_pending"
        blocking_reason = (
            f"Classification is verified ({matched_id}), but no matching active sector-template "
            "assignment is persisted."
        )

    return CompanyClassificationRead(
        company_id=company.id,
        legal_name=company.legal_name,
        common_name=company.common_name,
        sector=company.sector,
        industry=company.industry,
        classification_status=cls_status,
        review_status=review_status,
        classification_source=cls_source,
        effective_date=eff_date,
        source_reference=source_ref,
        data_source_id=data_source_id,
        retrieval_id=retrieval_id,
        raw_payload_id=raw_payload_id,
        normalized_record_id=norm_id,
        retrieved_at=retrieved_at,
        reviewed_by=reviewed_by,
        review_notes=review_notes,
        raw_reported_text=raw_reported_text,
        submitted_record=submitted_record,
        source_classification_text=source_classification_text,
        applicable_template_id=applicable_id,
        applicable_template_name=applicable_name,
        assignment_status=assignment_status,
        active_assignment_id=active_assignment.id if active_assignment else None,
        active_assignment_source=active_assignment.assignment_source if active_assignment else None,
        active_assignment_effective_date=(
            active_assignment.effective_date if active_assignment else None
        ),
        onboarding_state=onboarding_state,
        blocking_reason=blocking_reason,
    )


def _deactivate_current_assignments(db: Session, company_id: UUID) -> None:
    """Mark any active sector-template assignments historical without deleting history."""
    current_rows = list(
        db.scalars(
            select(SectorTemplateAssignment).where(
                SectorTemplateAssignment.company_id == company_id,
                SectorTemplateAssignment.is_current.is_(True),
            )
        ).all()
    )
    for row in current_rows:
        row.is_current = False
    if current_rows:
        db.flush()


def get_company_classification(db: Session, company_id: UUID) -> CompanyClassificationRead:
    """Return company classification, provenance, and template onboarding status."""
    company = db.get(Company, company_id)
    if company is None:
        raise NotFoundError(f"company {company_id} not found")
    latest_rec = _latest_classification_record(db, company_id)
    active_assignment = get_current_assignment(db, company_id)
    return _build_classification_read(db, company, latest_rec, active_assignment)


def _persist_classification_provenance(
    db: Session,
    *,
    company: Company,
    source: DataSource,
    source_reference: str,
    raw_text: str,
    normalized_data: dict[str, Any],
    notes: str | None,
) -> NormalizedRecord:
    now_utc = datetime.now(UTC)
    checksum = compute_sha256(raw_text)

    retrieval = SourceRetrieval(
        data_source_id=source.id,
        retrieved_at=now_utc,
        published_at=None,
        retrieval_status="succeeded",
        source_reference=source_reference,
        payload_checksum=checksum,
        metadata_json={
            "workflow": "company_classification",
            "company_id": str(company.id),
            "classification_status": normalized_data["classification_status"],
            "review_status": normalized_data["review_status"],
        },
    )
    db.add(retrieval)
    db.flush()

    raw_payload = RawPayload(
        retrieval_id=retrieval.id,
        content_type="application/json",
        raw_content=raw_text,
        payload_checksum=checksum,
        byte_size=len(raw_text.encode("utf-8")),
    )
    db.add(raw_payload)
    db.flush()

    norm = NormalizedRecord(
        data_source_id=source.id,
        retrieval_id=retrieval.id,
        raw_payload_id=raw_payload.id,
        security_id=None,
        record_domain="company_classification",
        transformation_id="company_classification.v1",
        transformed_at=now_utc,
        normalization_status="normalized",
        normalized_data_json=normalized_data,
        notes=notes,
    )
    db.add(norm)
    db.flush()
    return norm


def upsert_company_classification(
    db: Session,
    company_id: UUID,
    payload: CompanyClassificationUpsertRequest,
) -> CompanyClassificationRead:
    """Enrich or update a company's classification with full provenance and optional assignment."""
    company = db.get(Company, company_id)
    if company is None:
        raise NotFoundError(f"company {company_id} not found")

    source = _get_or_create_classification_source(
        db,
        classification_source=payload.classification_source,
        data_source_id=payload.data_source_id,
    )
    eff_date = payload.effective_date or datetime.now(UTC).date()
    matched_id, is_ambiguous = _match_exact_templates(payload.sector, payload.industry)

    if is_ambiguous:
        cls_status: ClassificationStatus = "ambiguous"
        review_status: ClassificationReviewStatus = "pending_review"
    elif payload.require_review:
        cls_status = "awaiting_review"
        review_status = "pending_review"
    elif matched_id is not None:
        cls_status = "verified"
        review_status = (
            "analyst_reviewed"
            if payload.classification_source == "analyst_reviewed"
            else "not_required"
        )
    else:
        cls_status = "unsupported"
        review_status = (
            "analyst_reviewed"
            if payload.classification_source == "analyst_reviewed"
            else "pending_review"
        )

    company.sector = payload.sector
    company.industry = payload.industry

    raw_text = payload.raw_reported_text or json.dumps(
        {
            "company_id": str(company.id),
            "legal_name": company.legal_name,
            "sector": payload.sector,
            "industry": payload.industry,
            "classification_source": payload.classification_source,
            "source_reference": payload.source_reference,
            "effective_date": eff_date.isoformat(),
        },
        sort_keys=True,
    )
    source_ref = payload.source_reference or f"analyst:{payload.assigned_by}"
    normalized_data = {
        "company_id": str(company.id),
        "sector": payload.sector,
        "industry": payload.industry,
        "classification_status": cls_status,
        "review_status": review_status,
        "classification_source": payload.classification_source,
        "effective_date": eff_date.isoformat(),
        "reviewed_by": (
            payload.assigned_by if review_status == "analyst_reviewed" else None
        ),
        "review_notes": payload.notes,
        "applicable_template_id": matched_id,
    }
    latest_rec = _persist_classification_provenance(
        db,
        company=company,
        source=source,
        source_reference=source_ref,
        raw_text=raw_text,
        normalized_data=normalized_data,
        notes=payload.notes,
    )

    active_assignment = get_current_assignment(db, company_id)
    if cls_status != "verified" or matched_id is None:
        _deactivate_current_assignments(db, company_id)
        active_assignment = None
    elif (
        not payload.auto_assign_template
        and active_assignment is not None
        and active_assignment.template_id != matched_id
    ):
        _deactivate_current_assignments(db, company_id)
        active_assignment = None

    db.commit()
    db.refresh(company)

    if (
        payload.auto_assign_template
        and cls_status == "verified"
        and matched_id is not None
        and (active_assignment is None or active_assignment.template_id != matched_id)
    ):
        assignment_source = (
            "manual"
            if payload.classification_source == "analyst_reviewed"
            else "exact_classification"
        )
        active_assignment = assign_sector_template(
            db,
            company_id,
            SectorTemplateAssignRequest(
                template_id=matched_id,
                assignment_reason=(
                    payload.notes
                    or (
                        f"Assigned from {payload.classification_source} "
                        f"classification ({source_ref})"
                    )
                ),
                effective_date=eff_date,
                assigned_by=payload.assigned_by,
                assignment_source=assignment_source,
            ),
        )

    return _build_classification_read(db, company, latest_rec, active_assignment)


def review_company_classification(
    db: Session,
    company_id: UUID,
    payload: CompanyClassificationReviewRequest,
) -> CompanyClassificationRead:
    """Approve or reject a proposed company classification and optionally assign its template."""
    company = db.get(Company, company_id)
    if company is None:
        raise NotFoundError(f"company {company_id} not found")

    prior_rec = _latest_classification_record(db, company_id)
    target_sector = payload.sector if payload.sector is not None else company.sector
    target_industry = payload.industry if payload.industry is not None else company.industry
    eff_date = payload.effective_date or datetime.now(UTC).date()

    if payload.decision == "reject":
        cls_status: ClassificationStatus = "pending"
        review_status: ClassificationReviewStatus = "rejected"
        matched_id = None
        company.sector = None
        company.industry = None
    else:
        if not target_sector and not target_industry:
            raise ValidationDomainError(
                "cannot approve classification when both sector and industry are empty"
            )
        matched_id, is_ambiguous = _match_exact_templates(target_sector, target_industry)
        if is_ambiguous:
            raise ValidationDomainError(
                "cannot approve ambiguous classification where sector and industry map to "
                "conflicting templates; provide an unambiguous sector/industry"
            )
        company.sector = target_sector
        company.industry = target_industry
        cls_status = "verified" if matched_id is not None else "unsupported"
        review_status = "analyst_reviewed"

    source = _get_or_create_classification_source(
        db,
        classification_source="analyst_reviewed",
        data_source_id=None,
    )
    raw_text = json.dumps(
        {
            "company_id": str(company.id),
            "decision": payload.decision,
            "prior_normalized_record_id": str(prior_rec.id) if prior_rec else None,
            "sector": company.sector,
            "industry": company.industry,
            "reviewed_by": payload.reviewed_by,
            "review_notes": payload.review_notes,
            "effective_date": eff_date.isoformat(),
        },
        sort_keys=True,
    )
    normalized_data = {
        "company_id": str(company.id),
        "sector": company.sector,
        "industry": company.industry,
        "classification_status": cls_status,
        "review_status": review_status,
        "classification_source": "analyst_reviewed",
        "effective_date": eff_date.isoformat(),
        "reviewed_by": payload.reviewed_by,
        "review_notes": payload.review_notes,
        "applicable_template_id": matched_id,
    }
    latest_rec = _persist_classification_provenance(
        db,
        company=company,
        source=source,
        source_reference=f"review:{payload.reviewed_by}:{payload.decision}",
        raw_text=raw_text,
        normalized_data=normalized_data,
        notes=payload.review_notes,
    )

    active_assignment = get_current_assignment(db, company_id)
    if payload.decision == "reject" or cls_status != "verified" or matched_id is None:
        _deactivate_current_assignments(db, company_id)
        active_assignment = None
    elif (
        not payload.assign_template
        and active_assignment is not None
        and active_assignment.template_id != matched_id
    ):
        _deactivate_current_assignments(db, company_id)
        active_assignment = None

    db.commit()
    db.refresh(company)

    if (
        payload.decision == "approve"
        and payload.assign_template
        and matched_id is not None
        and (active_assignment is None or active_assignment.template_id != matched_id)
    ):
        active_assignment = assign_sector_template(
            db,
            company_id,
            SectorTemplateAssignRequest(
                template_id=matched_id,
                assignment_reason=(
                    payload.review_notes
                    or f"Analyst-reviewed classification approved by {payload.reviewed_by}"
                ),
                effective_date=eff_date,
                assigned_by=payload.reviewed_by,
                assignment_source="manual",
            ),
        )

    return _build_classification_read(db, company, latest_rec, active_assignment)
