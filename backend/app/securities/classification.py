"""Company classification, provenance, review, and template-onboarding services."""

import json
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import String, and_, case, cast, exists, func, or_, select
from sqlalchemy.orm import Session

from app.provenance.models import DataSource, NormalizedRecord, RawPayload, SourceRetrieval
from app.provenance.service import compute_sha256
from app.sector_templates.catalogue import EXACT_CLASSIFICATION_MAP, TEMPLATE_CATALOGUE
from app.sector_templates.models import SectorTemplateAssignment
from app.sector_templates.schemas import SectorTemplateAssignRequest
from app.sector_templates.service import assign_sector_template, get_current_assignment
from app.securities.models import Company, Security
from app.securities.schemas import (
    AssignmentStatus,
    ClassificationQueueFilter,
    ClassificationQueueItemRead,
    ClassificationQueueSymbolRead,
    ClassificationReviewQueueResponse,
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


def _latest_classification_record(db: Session, company_id: UUID) -> NormalizedRecord | None:
    norm_cid_key = func.lower(
        func.replace(NormalizedRecord.normalized_data_json["company_id"].as_string(), "-", "")
    )
    target_key = str(company_id).replace("-", "").lower()
    stmt = (
        select(NormalizedRecord)
        .where(
            NormalizedRecord.record_domain == "company_classification",
            NormalizedRecord.transformation_id == "company_classification.v1",
            norm_cid_key == target_key,
        )
        .order_by(
            NormalizedRecord.transformed_at.desc(),
            NormalizedRecord.created_at.desc(),
            NormalizedRecord.id.desc(),
        )
        .limit(1)
    )
    return db.scalars(stmt).first()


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
        data_source = db.get(DataSource, latest_rec.data_source_id)
        source_ref = retrieval.source_reference if retrieval else None
        source_provider_name = data_source.provider_name if data_source else None
        source_licensing_status = data_source.licensing_status if data_source else None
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
            data.get("submitted_record") if isinstance(data.get("submitted_record"), dict) else None
        )
        source_classification_text = (
            data.get("source_classification_text")
            if isinstance(data.get("source_classification_text"), str)
            else None
        )
        norm_id = latest_rec.id
    else:
        source_ref = None
        source_provider_name = None
        source_licensing_status = None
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

    active_assignment_count = (
        db.scalar(
            select(func.count(SectorTemplateAssignment.id)).where(
                SectorTemplateAssignment.company_id == company.id,
                SectorTemplateAssignment.is_current.is_(True),
            )
        )
        or 0
    )
    if active_assignment_count > 1:
        assignment_status: AssignmentStatus = "unresolved"
    elif active_assignment is not None:
        assignment_status = "assigned"
    elif matched_id is not None:
        assignment_status = "exact_classification_match"
    elif cls_status in {"pending", "awaiting_review"}:
        assignment_status = "unassigned"
    else:
        assignment_status = "unresolved"

    blocking_reason: str | None = None
    is_review_ok = review_status in {"not_required", "analyst_reviewed"}
    is_verified_match = (
        cls_status == "verified" and is_review_ok and not is_ambiguous and matched_id is not None
    )
    has_matching_assignment = (
        active_assignment_count == 1
        and active_assignment is not None
        and matched_id is not None
        and active_assignment.template_id == matched_id
    )

    if latest_rec is not None and is_verified_match and has_matching_assignment:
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
        if active_assignment_count > 1:
            blocking_reason = (
                "Company has multiple active sector-template assignments and requires "
                "reconciliation."
            )
        elif latest_rec is None:
            blocking_reason = (
                "Legacy company classification has no persisted reviewed record; review "
                "classification and assign a sector template."
            )
        elif active_assignment is not None and active_assignment.template_id != matched_id:
            blocking_reason = (
                f"Active sector-template assignment ({active_assignment.template_id}) does not "
                f"match verified classification ({matched_id})."
            )
        else:
            blocking_reason = (
                f"Classification is verified ({matched_id}), but no matching active "
                "sector-template assignment is persisted."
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
        source_provider_name=source_provider_name,
        source_licensing_status=source_licensing_status,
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
        "reviewed_by": (payload.assigned_by if review_status == "analyst_reviewed" else None),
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
    prior_data = (prior_rec.normalized_data_json or {}) if prior_rec else {}
    prior_ret = db.get(SourceRetrieval, prior_rec.retrieval_id) if prior_rec else None
    prior_src = db.get(DataSource, prior_rec.data_source_id) if prior_rec else None
    target_sector = payload.sector if payload.sector is not None else company.sector
    target_industry = payload.industry if payload.industry is not None else company.industry
    eff_date = payload.effective_date or datetime.now(UTC).date()
    reviewed_at = datetime.now(UTC)

    if payload.decision == "reject":
        cls_status: ClassificationStatus = "pending"
        review_status: ClassificationReviewStatus = "rejected"
        matched_id = None
        company.sector = None
        company.industry = None
        source = _get_or_create_classification_source(
            db,
            classification_source="analyst_reviewed",
            data_source_id=payload.data_source_id,
        )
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
        source = _get_or_create_classification_source(
            db,
            classification_source="analyst_reviewed",
            data_source_id=payload.data_source_id,
        )
        if (
            prior_rec is not None
            and payload.data_source_id is None
            and prior_src is not None
            and prior_src.licensing_status in {"prohibited", "unknown"}
        ):
            if prior_src.licensing_status == "prohibited":
                raise ValidationDomainError(
                    f"cannot approve classification backed by prohibited source "
                    f"'{prior_src.provider_name}' without new permitted evidence"
                )
            if not (payload.source_reference and payload.review_notes):
                raise ValidationDomainError(
                    f"cannot approve classification backed by unreviewed source "
                    f"'{prior_src.provider_name}' (licensing_status='unknown') without "
                    "explicit source_reference and review_notes"
                )
        has_prior_evidence = (
            prior_ret is not None
            and prior_ret.retrieval_status == "succeeded"
            and bool(prior_ret.source_reference)
            and prior_src is not None
            and prior_src.licensing_status not in {"prohibited", "unknown"}
        )
        if not payload.review_notes and not payload.source_reference and not has_prior_evidence:
            raise ValidationDomainError(
                "Cannot approve classification without supporting evidence "
                "(review_notes, source_reference, or verified prior retrieval)."
            )
        company.sector = target_sector
        company.industry = target_industry
        cls_status = "verified" if matched_id is not None else "unsupported"
        review_status = "analyst_reviewed"

    submitted_snapshot = (
        {
            "sector": prior_data.get("sector"),
            "industry": prior_data.get("industry"),
            "classification_source": prior_data.get("classification_source"),
            "source_reference": prior_ret.source_reference if prior_ret else None,
        }
        if prior_rec is not None
        else None
    )
    resolved_source_ref = (
        payload.source_reference
        or (prior_ret.source_reference if prior_ret and prior_ret.source_reference else None)
        or f"review:{payload.reviewed_by}:{payload.decision}"
    )
    raw_text = json.dumps(
        {
            "company_id": str(company.id),
            "decision": payload.decision,
            "prior_normalized_record_id": str(prior_rec.id) if prior_rec else None,
            "submitted_record": submitted_snapshot,
            "sector": company.sector,
            "industry": company.industry,
            "reviewed_by": payload.reviewed_by,
            "review_notes": payload.review_notes,
            "source_reference": resolved_source_ref,
            "effective_date": eff_date.isoformat(),
            "reviewed_at": reviewed_at.isoformat(),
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
        "reviewed_at": reviewed_at.isoformat(),
        "review_notes": payload.review_notes,
        "applicable_template_id": matched_id,
        "prior_normalized_record_id": str(prior_rec.id) if prior_rec else None,
        "submitted_record": submitted_snapshot,
        "reviewed_classification": {
            "sector": company.sector,
            "industry": company.industry,
        },
    }
    latest_rec = _persist_classification_provenance(
        db,
        company=company,
        source=source,
        source_reference=resolved_source_ref,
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


def list_classification_review_queue(
    db: Session,
    *,
    q: str | None = None,
    queue_filter: ClassificationQueueFilter = "needs_attention",
    limit: int = 20,
    offset: int = 0,
) -> ClassificationReviewQueueResponse:
    """Return a SQL-filtered, SQL-paginated queue of companies for classification review."""
    norm_cid_key = func.lower(
        func.replace(NormalizedRecord.normalized_data_json["company_id"].as_string(), "-", "")
    )
    cls_ranked = (
        select(
            NormalizedRecord.id.label("norm_id"),
            norm_cid_key.label("cid_key"),
            NormalizedRecord.normalized_data_json["classification_status"]
            .as_string()
            .label("cls_status"),
            NormalizedRecord.normalized_data_json["review_status"]
            .as_string()
            .label("review_status"),
            func.row_number()
            .over(
                partition_by=norm_cid_key,
                order_by=(
                    NormalizedRecord.transformed_at.desc(),
                    NormalizedRecord.created_at.desc(),
                    NormalizedRecord.id.desc(),
                ),
            )
            .label("rn"),
        )
        .where(
            NormalizedRecord.record_domain == "company_classification",
            NormalizedRecord.transformation_id == "company_classification.v1",
        )
        .subquery()
    )
    latest_cls_sq = select(cls_ranked).where(cls_ranked.c.rn == 1).subquery()

    assign_agg_sq = (
        select(
            SectorTemplateAssignment.company_id.label("company_id"),
            func.count(SectorTemplateAssignment.id).label("active_count"),
            func.min(SectorTemplateAssignment.template_id).label("active_template_id"),
        )
        .where(SectorTemplateAssignment.is_current.is_(True))
        .group_by(SectorTemplateAssignment.company_id)
        .subquery()
    )

    company_cid_key = func.lower(func.replace(cast(Company.id, String), "-", ""))
    joined_from = Company.__table__.outerjoin(
        latest_cls_sq, latest_cls_sq.c.cid_key == company_cid_key
    ).outerjoin(assign_agg_sq, assign_agg_sq.c.company_id == Company.id)

    sec_key = func.replace(
        func.replace(func.lower(func.trim(func.coalesce(Company.sector, ""))), " ", "_"),
        "-",
        "_",
    )
    ind_key = func.replace(
        func.replace(func.lower(func.trim(func.coalesce(Company.industry, ""))), " ", "_"),
        "-",
        "_",
    )
    sec_tmpl = case(EXACT_CLASSIFICATION_MAP, value=sec_key, else_=None)
    ind_tmpl = case(EXACT_CLASSIFICATION_MAP, value=ind_key, else_=None)
    is_ambiguous_expr = and_(
        sec_tmpl.is_not(None),
        ind_tmpl.is_not(None),
        sec_tmpl != ind_tmpl,
    )
    matched_id_expr = case(
        (is_ambiguous_expr, None),
        (sec_tmpl.is_not(None), sec_tmpl),
        else_=ind_tmpl,
    )
    has_text_expr = or_(
        func.trim(func.coalesce(Company.sector, "")) != "",
        func.trim(func.coalesce(Company.industry, "")) != "",
    )
    legacy_cls_status = case(
        (func.not_(has_text_expr), "pending"),
        (is_ambiguous_expr, "ambiguous"),
        (matched_id_expr.is_not(None), "verified"),
        else_="unsupported",
    )
    legacy_review_status = case(
        (
            or_(func.not_(has_text_expr), is_ambiguous_expr, matched_id_expr.is_(None)),
            "pending_review",
        ),
        else_="not_required",
    )
    eff_cls_status = case(
        (
            latest_cls_sq.c.norm_id.is_not(None),
            func.coalesce(latest_cls_sq.c.cls_status, "pending"),
        ),
        else_=legacy_cls_status,
    )
    eff_review_status = case(
        (
            latest_cls_sq.c.norm_id.is_not(None),
            func.coalesce(latest_cls_sq.c.review_status, "not_required"),
        ),
        else_=legacy_review_status,
    )

    active_count_expr = func.coalesce(assign_agg_sq.c.active_count, 0)
    has_assignment_gap_expr = or_(
        and_(active_count_expr == 0, matched_id_expr.is_not(None)),
        active_count_expr > 1,
        and_(
            active_count_expr == 1,
            or_(
                matched_id_expr.is_(None),
                assign_agg_sq.c.active_template_id != matched_id_expr,
                eff_cls_status != "verified",
            ),
        ),
    )
    is_legacy_unreviewed_expr = and_(
        latest_cls_sq.c.norm_id.is_(None),
        matched_id_expr.is_not(None),
    )
    needs_attention_expr = or_(
        eff_cls_status.in_(["pending", "awaiting_review", "ambiguous", "unsupported"]),
        eff_review_status == "pending_review",
        has_assignment_gap_expr,
        is_legacy_unreviewed_expr,
    )

    where_clauses: list[Any] = []
    query_text = q.strip().lower() if q else ""
    if query_text:
        like_pat = f"%{query_text}%"
        sec_match = exists(
            select(1).where(
                Security.company_id == Company.id,
                or_(
                    func.lower(Security.symbol).like(like_pat),
                    func.lower(func.coalesce(Security.bse_security_code, "")).like(like_pat),
                    func.lower(func.coalesce(Security.isin, "")).like(like_pat),
                ),
            )
        )
        where_clauses.append(
            or_(
                func.lower(Company.legal_name).like(like_pat),
                func.lower(Company.common_name).like(like_pat),
                sec_match,
            )
        )

    if queue_filter == "needs_attention":
        where_clauses.append(needs_attention_expr)
    elif queue_filter == "pending":
        where_clauses.append(eff_cls_status == "pending")
    elif queue_filter == "awaiting_review":
        where_clauses.append(
            or_(eff_cls_status == "awaiting_review", eff_review_status == "pending_review")
        )
    elif queue_filter == "ambiguous":
        where_clauses.append(eff_cls_status == "ambiguous")
    elif queue_filter == "unsupported":
        where_clauses.append(eff_cls_status == "unsupported")
    elif queue_filter == "assignment_gap":
        where_clauses.append(has_assignment_gap_expr)

    priority_expr = case(
        (
            or_(
                eff_cls_status.in_(["awaiting_review", "ambiguous"]),
                eff_review_status == "pending_review",
            ),
            0,
        ),
        (or_(has_assignment_gap_expr, is_legacy_unreviewed_expr), 1),
        (eff_cls_status == "unsupported", 2),
        (needs_attention_expr, 3),
        else_=4,
    )

    total = (
        db.scalar(select(func.count(Company.id)).select_from(joined_from).where(*where_clauses))
        or 0
    )

    page_rows = db.execute(
        select(Company.id, latest_cls_sq.c.norm_id)
        .select_from(joined_from)
        .where(*where_clauses)
        .order_by(priority_expr.asc(), func.lower(Company.legal_name).asc(), Company.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()

    if not page_rows:
        return ClassificationReviewQueueResponse(
            total=total,
            limit=limit,
            offset=offset,
            filter=queue_filter,
            items=[],
        )

    page_company_ids = [row[0] for row in page_rows]
    norm_id_by_company = {row[0]: row[1] for row in page_rows if row[1] is not None}
    page_norm_ids = list(norm_id_by_company.values())

    companies_by_id = {
        c.id: c for c in db.scalars(select(Company).where(Company.id.in_(page_company_ids))).all()
    }
    secs_by_company: dict[UUID, list[Security]] = {}
    for sec in db.scalars(
        select(Security)
        .where(Security.company_id.in_(page_company_ids))
        .order_by(Security.exchange.asc(), Security.symbol.asc())
    ).all():
        secs_by_company.setdefault(sec.company_id, []).append(sec)

    current_assignments_by_company: dict[UUID, list[SectorTemplateAssignment]] = {}
    for assign in db.scalars(
        select(SectorTemplateAssignment)
        .where(
            SectorTemplateAssignment.company_id.in_(page_company_ids),
            SectorTemplateAssignment.is_current.is_(True),
        )
        .order_by(
            SectorTemplateAssignment.effective_date.desc(),
            SectorTemplateAssignment.changed_at.desc(),
            SectorTemplateAssignment.created_at.desc(),
        )
    ).all():
        current_assignments_by_company.setdefault(assign.company_id, []).append(assign)

    recs_by_id = (
        {
            r.id: r
            for r in db.scalars(
                select(NormalizedRecord).where(NormalizedRecord.id.in_(page_norm_ids))
            ).all()
        }
        if page_norm_ids
        else {}
    )
    src_ids = {r.data_source_id for r in recs_by_id.values()}
    sources_by_id = (
        {s.id: s for s in db.scalars(select(DataSource).where(DataSource.id.in_(src_ids))).all()}
        if src_ids
        else {}
    )
    ret_ids = {r.retrieval_id for r in recs_by_id.values()}
    retrievals_by_id = (
        {
            r.id: r
            for r in db.scalars(
                select(SourceRetrieval).where(SourceRetrieval.id.in_(ret_ids))
            ).all()
        }
        if ret_ids
        else {}
    )
    raw_ids = {r.raw_payload_id for r in recs_by_id.values() if r.raw_payload_id is not None}
    raw_by_id = (
        {rp.id: rp for rp in db.scalars(select(RawPayload).where(RawPayload.id.in_(raw_ids))).all()}
        if raw_ids
        else {}
    )

    items: list[ClassificationQueueItemRead] = []
    for cid in page_company_ids:
        company = companies_by_id[cid]
        comp_secs = secs_by_company.get(cid, [])
        isin_val = comp_secs[0].isin if comp_secs else None
        norm_id = norm_id_by_company.get(cid)
        latest_rec = recs_by_id.get(norm_id) if norm_id is not None else None
        data: dict[str, Any] = latest_rec.normalized_data_json if latest_rec else {}
        matched_id, is_ambiguous = _match_exact_templates(company.sector, company.industry)
        active_list = current_assignments_by_company.get(cid, [])
        active_assign = active_list[0] if active_list else None
        active_count = len(active_list)

        if latest_rec is not None:
            cls_status: ClassificationStatus = data.get("classification_status", "pending")
            review_status: ClassificationReviewStatus = data.get("review_status", "not_required")
            cls_source: ClassificationSourceKind | None = data.get("classification_source")
            raw_eff = data.get("effective_date")
            eff_date = date.fromisoformat(raw_eff) if isinstance(raw_eff, str) else None
            reviewed_by = data.get("reviewed_by")
            review_notes = data.get("review_notes")
            ret = retrievals_by_id.get(latest_rec.retrieval_id)
            src = sources_by_id.get(latest_rec.data_source_id)
            source_ref = ret.source_reference if ret else None
            source_provider_name = src.provider_name if src else None
            source_licensing_status = src.licensing_status if src else None
            if isinstance(data.get("source_row_raw"), str):
                raw_reported_text = data["source_row_raw"]
            elif data.get("batch_id") is not None:
                raw_reported_text = data.get("review_notes")
            else:
                rp = raw_by_id.get(latest_rec.raw_payload_id) if latest_rec.raw_payload_id else None
                raw_reported_text = rp.raw_content if rp else None
            submitted_record = (
                data.get("submitted_record")
                if isinstance(data.get("submitted_record"), dict)
                else None
            )
        else:
            eff_date = None
            reviewed_by = None
            review_notes = None
            source_ref = None
            source_provider_name = None
            source_licensing_status = None
            raw_reported_text = None
            submitted_record = None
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

        applicable_id = active_assign.template_id if active_assign else matched_id
        if active_count > 1:
            assignment_status: AssignmentStatus = "unresolved"
        elif active_assign is not None:
            assignment_status = "assigned"
        elif matched_id is not None:
            assignment_status = "exact_classification_match"
        elif cls_status in {"pending", "awaiting_review"}:
            assignment_status = "unassigned"
        else:
            assignment_status = "unresolved"

        is_review_ok = review_status in {"not_required", "analyst_reviewed"}
        is_verified_match = (
            cls_status == "verified"
            and is_review_ok
            and not is_ambiguous
            and matched_id is not None
        )
        has_matching_assignment = (
            active_count == 1
            and active_assign is not None
            and matched_id is not None
            and active_assign.template_id == matched_id
        )
        blocking_reason: str | None = None
        if latest_rec is not None and is_verified_match and has_matching_assignment:
            onboarding_state: OnboardingState = "research_ready"
        elif cls_status == "pending":
            onboarding_state = "classification_pending"
            blocking_reason = (
                "Company classification was rejected or is missing; submit or review "
                "classification before assigning a sector template."
            )
        elif cls_status in {"awaiting_review", "ambiguous"} or review_status == "pending_review":
            onboarding_state = "classification_awaiting_review"
            blocking_reason = "Company classification is awaiting analyst review."
        elif cls_status == "unsupported" or matched_id is None:
            onboarding_state = "unsupported_classification"
            blocking_reason = "Classification does not match a supported sector template."
        else:
            onboarding_state = "template_assignment_pending"
            if active_count > 1:
                blocking_reason = (
                    "Company has multiple active sector-template assignments and requires "
                    "reconciliation."
                )
            elif latest_rec is None:
                blocking_reason = (
                    "Legacy company classification has no persisted reviewed record; review "
                    "classification and assign a sector template."
                )
            elif active_assign is not None and active_assign.template_id != matched_id:
                blocking_reason = (
                    f"Active sector-template assignment ({active_assign.template_id}) does not "
                    f"match verified classification ({matched_id})."
                )
            else:
                blocking_reason = (
                    "Verified classification is missing an active template assignment."
                )

        attention_reasons: list[str] = []
        if cls_status == "pending":
            attention_reasons.append(
                "rejected_classification"
                if review_status == "rejected"
                else "pending_classification"
            )
        elif cls_status == "awaiting_review" or review_status == "pending_review":
            attention_reasons.append("awaiting_review")
        elif cls_status == "ambiguous":
            attention_reasons.append("ambiguous_classification")
        elif cls_status == "unsupported":
            attention_reasons.append("unsupported_classification")
        elif latest_rec is None and matched_id is not None:
            attention_reasons.append("legacy_classification_unreviewed")

        has_assignment_gap = False
        if active_count == 0 and matched_id is not None:
            attention_reasons.append("missing_active_assignment")
            has_assignment_gap = True
        elif active_count > 1:
            attention_reasons.append("multiple_active_assignments")
            has_assignment_gap = True
        elif active_assign is not None and (
            matched_id is None
            or active_assign.template_id != matched_id
            or cls_status != "verified"
        ):
            attention_reasons.append("inconsistent_assignment")
            has_assignment_gap = True

        items.append(
            ClassificationQueueItemRead(
                company_id=company.id,
                legal_name=company.legal_name,
                common_name=company.common_name,
                isin=isin_val,
                symbols=[
                    ClassificationQueueSymbolRead(
                        security_id=s.id,
                        exchange=s.exchange,  # type: ignore[arg-type]
                        symbol=s.symbol,
                        bse_security_code=s.bse_security_code,
                        isin=s.isin,
                    )
                    for s in comp_secs
                ],
                sector=company.sector,
                industry=company.industry,
                classification_status=cls_status,
                review_status=review_status,
                classification_source=cls_source,
                onboarding_state=onboarding_state,
                assignment_status=assignment_status,
                applicable_template_id=applicable_id,
                active_assignment_id=active_assign.id if active_assign else None,
                active_assignment_count=active_count,
                has_assignment_gap=has_assignment_gap,
                source_provider_name=source_provider_name,
                source_licensing_status=source_licensing_status,
                source_reference=source_ref,
                raw_reported_text=raw_reported_text,
                submitted_record=submitted_record,
                reviewed_by=reviewed_by,
                review_notes=review_notes,
                effective_date=eff_date,
                blocking_reason=blocking_reason,
                attention_reasons=attention_reasons,
            )
        )

    return ClassificationReviewQueueResponse(
        total=total,
        limit=limit,
        offset=offset,
        filter=queue_filter,
        items=items,
    )
