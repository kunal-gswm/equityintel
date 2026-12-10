"""Controlled batch company-profile enrichment, coverage, and preview services."""

import csv
import io
import json
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.provenance.models import DataSource, NormalizedRecord, RawPayload, SourceRetrieval
from app.provenance.service import compute_sha256
from app.sector_templates.models import SectorTemplateAssignment
from app.securities.classification import (
    _deactivate_current_assignments,
    _match_exact_templates,
    _validate_source_licensing,
)
from app.securities.models import Company, IsinIssuer, Security
from app.securities.schemas import (
    BatchEnrichmentItemResult,
    BatchEnrichmentReport,
    BatchEnrichmentRequest,
    BatchEnrichmentSummary,
    ClassificationCoverageRead,
    CompanyDataCoverageRead,
    CompanyResearchProfileRead,
    EnrichmentCandidatePreview,
    EnrichmentPreviewResponse,
    EnrichmentRecordInput,
    ExchangeCode,
    OnboardingState,
    ResearchCoverageReportRead,
    TemplateBreakdownRead,
)
from app.securities.service import NotFoundError, ValidationDomainError

BATCH_IMPORT_SOURCE_NAME = "Controlled Classification Batch Import"


def _latest_classification_map(db: Session) -> dict[UUID, dict[str, Any]]:
    """Bulk-load the latest company_classification record per company_id (no N+1)."""
    stmt = (
        select(NormalizedRecord)
        .where(
            NormalizedRecord.record_domain == "company_classification",
            NormalizedRecord.transformation_id == "company_classification.v1",
        )
        .order_by(NormalizedRecord.transformed_at.desc(), NormalizedRecord.created_at.desc())
    )
    latest_by_company: dict[UUID, dict[str, Any]] = {}
    for rec in db.scalars(stmt).all():
        data = rec.normalized_data_json or {}
        raw_cid = data.get("company_id")
        if not isinstance(raw_cid, str):
            continue
        try:
            cid = UUID(raw_cid)
        except ValueError:
            continue
        if cid not in latest_by_company:
            latest_by_company[cid] = data
    return latest_by_company


def _evaluate_company_state(
    company: Company,
    cls_data: dict[str, Any] | None,
    active_assignment: SectorTemplateAssignment | None,
) -> tuple[str, OnboardingState]:
    matched_id, is_ambiguous = _match_exact_templates(company.sector, company.industry)

    if cls_data is not None:
        cls_status = str(cls_data.get("classification_status", "pending"))
        review_status = str(cls_data.get("review_status", "not_required"))
    else:
        if not company.sector and not company.industry:
            cls_status = "pending"
            review_status = "pending_review"
        elif is_ambiguous:
            cls_status = "ambiguous"
            review_status = "pending_review"
        elif matched_id is not None:
            cls_status = "verified"
            review_status = "not_required"
        else:
            cls_status = "unsupported"
            review_status = "pending_review"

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

    if is_verified_match and (has_matching_assignment or cls_data is None):
        return cls_status, "research_ready"
    if cls_status == "pending":
        return cls_status, "classification_pending"
    if cls_status in {"awaiting_review", "ambiguous"} or review_status == "pending_review":
        return cls_status, "classification_awaiting_review"
    if cls_status == "unsupported" or matched_id is None:
        return cls_status, "unsupported_classification"
    return cls_status, "template_assignment_pending"


def get_classification_coverage(db: Session) -> ClassificationCoverageRead:
    """Compute aggregate classification and research-readiness coverage across all companies."""
    companies = list(db.scalars(select(Company)).all())
    total_securities = db.scalar(select(func.count(Security.id))) or 0
    active_assignments = {
        a.company_id: a
        for a in db.scalars(
            select(SectorTemplateAssignment).where(SectorTemplateAssignment.is_current.is_(True))
        ).all()
    }
    latest_cls = _latest_classification_map(db)

    classified_companies = 0
    pending_companies = 0
    verified_classifications = 0
    awaiting_review = 0
    unsupported_classifications = 0
    ambiguous_classifications = 0
    valid_template_assignments = 0
    research_ready_companies = 0

    for company in companies:
        if company.sector or company.industry:
            classified_companies += 1
        active_assign = active_assignments.get(company.id)
        cls_status, onboarding_state = _evaluate_company_state(
            company,
            latest_cls.get(company.id),
            active_assign,
        )
        if cls_status == "pending":
            pending_companies += 1
        elif cls_status == "verified":
            verified_classifications += 1
        elif cls_status == "awaiting_review":
            awaiting_review += 1
        elif cls_status == "unsupported":
            unsupported_classifications += 1
        elif cls_status == "ambiguous":
            ambiguous_classifications += 1

        if onboarding_state == "research_ready":
            research_ready_companies += 1
            if active_assign is not None:
                valid_template_assignments += 1

    return ClassificationCoverageRead(
        total_companies=len(companies),
        total_securities=total_securities,
        classified_companies=classified_companies,
        pending_companies=pending_companies,
        verified_classifications=verified_classifications,
        awaiting_review=awaiting_review,
        unsupported_classifications=unsupported_classifications,
        ambiguous_classifications=ambiguous_classifications,
        active_template_assignments=len(active_assignments),
        valid_template_assignments=valid_template_assignments,
        research_ready_companies=research_ready_companies,
    )


def preview_enrichment_candidates(
    db: Session,
    *,
    exchange: ExchangeCode | None = None,
    limit: int = 100,
) -> EnrichmentPreviewResponse:
    """Return a bounded preview of companies currently missing classification."""
    companies = {c.id: c for c in db.scalars(select(Company).order_by(Company.legal_name)).all()}
    sec_stmt = select(Security)
    if exchange is not None:
        sec_stmt = sec_stmt.where(Security.exchange == exchange)
    securities = list(db.scalars(sec_stmt).all())

    secs_by_company: dict[UUID, list[Security]] = {}
    for sec in securities:
        secs_by_company.setdefault(sec.company_id, []).append(sec)

    latest_cls = _latest_classification_map(db)
    active_assignments = {
        a.company_id: a
        for a in db.scalars(
            select(SectorTemplateAssignment).where(SectorTemplateAssignment.is_current.is_(True))
        ).all()
    }

    eligible: list[EnrichmentCandidatePreview] = []
    for cid, company in companies.items():
        comp_secs = secs_by_company.get(cid, [])
        if exchange is not None and not comp_secs:
            continue
        cls_status, onboarding_state = _evaluate_company_state(
            company, latest_cls.get(cid), active_assignments.get(cid)
        )
        if cls_status != "pending":
            continue
        eligible.append(
            EnrichmentCandidatePreview(
                company_id=cid,
                legal_name=company.legal_name,
                common_name=company.common_name,
                symbols=sorted({s.symbol for s in comp_secs}),
                isins=sorted({s.isin for s in comp_secs}),
                onboarding_state=onboarding_state,
            )
        )

    return EnrichmentPreviewResponse(
        total_eligible=len(eligible),
        limit=limit,
        exchange=exchange,
        candidates=eligible[:limit],
    )


def _clean(val: str | None) -> str | None:
    if val is None:
        return None
    cleaned = " ".join(val.strip().split())
    return cleaned or None


def _parse_enrichment_csv(
    csv_content: str,
    default_source_ref: str,
    limit: int,
) -> tuple[list[EnrichmentRecordInput], list[dict[str, str]]]:
    stripped = csv_content.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(stripped))
    if not reader.fieldnames:
        raise ValidationDomainError("enrichment CSV is empty or missing header row")

    records: list[EnrichmentRecordInput] = []
    submitted_rows: list[dict[str, str]] = []
    for row in reader:
        raw_submitted_row = {
            (k if k is not None else ""): (v if v is not None else "")
            for k, v in row.items()
        }
        norm_row = {
            (k.strip().upper() if k else ""): (v.strip() if v else "")
            for k, v in row.items()
        }
        raw_cid = _clean(norm_row.get("COMPANY_ID"))
        cid = UUID(raw_cid) if raw_cid else None
        raw_eff = _clean(norm_row.get("EFFECTIVE_DATE"))
        eff_date = date.fromisoformat(raw_eff) if raw_eff else None
        raw_req_rev = _clean(norm_row.get("REQUIRE_REVIEW"))
        req_rev = (
            raw_req_rev.lower() in {"1", "true", "yes"}
            if raw_req_rev is not None
            else None
        )
        src_kind = _clean(norm_row.get("CLASSIFICATION_SOURCE")) or "exchange_disclosure"
        if src_kind not in {"external_filing", "exchange_disclosure", "analyst_reviewed"}:
            raise ValidationDomainError(f"unsupported classification_source '{src_kind}' in CSV")

        records.append(
            EnrichmentRecordInput(
                company_id=cid,
                isin=_clean(norm_row.get("ISIN") or norm_row.get("ISIN NUMBER")),
                symbol=_clean(norm_row.get("SYMBOL")),
                legal_name=_clean(norm_row.get("LEGAL_NAME") or norm_row.get("COMPANY_NAME")),
                sector=_clean(norm_row.get("SECTOR")),
                industry=_clean(norm_row.get("INDUSTRY")),
                source_classification_text=_clean(
                    norm_row.get("SOURCE_CLASSIFICATION_TEXT") or norm_row.get("RAW_CLASSIFICATION")
                ),
                source_reference=_clean(norm_row.get("SOURCE_REFERENCE")) or default_source_ref,
                effective_date=eff_date,
                classification_source=src_kind,  # type: ignore[arg-type]
                require_review=req_rev,
            )
        )
        submitted_rows.append(raw_submitted_row)
        if len(records) > limit:
            raise ValidationDomainError(
                f"CSV record count exceeds batch limit ({limit})"
            )
    return records, submitted_rows


def _resolve_classification_source_for_batch(
    db: Session,
    *,
    data_source_id: UUID | None,
    dry_run: bool,
) -> DataSource | None:
    if data_source_id is not None:
        source = db.get(DataSource, data_source_id)
        if source is None:
            raise NotFoundError(f"data_source {data_source_id} not found")
        _validate_source_licensing(source)
        if source.provider_name != BATCH_IMPORT_SOURCE_NAME:
            raise ValidationDomainError(
                f"data_source '{source.provider_name}' cannot be used for controlled batch "
                f"import; expected '{BATCH_IMPORT_SOURCE_NAME}'"
            )
        return source

    existing = db.scalars(
        select(DataSource).where(DataSource.provider_name == BATCH_IMPORT_SOURCE_NAME)
    ).first()
    if existing is not None:
        _validate_source_licensing(existing)
        return existing

    if dry_run:
        return None

    source = DataSource(
        provider_name=BATCH_IMPORT_SOURCE_NAME,
        source_type="REFERENCE_MASTER",
        licensing_status="restricted",
        terms_reference=(
            "Caller-supplied classification batch import; unverified until explicit analyst review."
        ),
        description=(
            "Source registry entry for controlled CSV/JSON company classification batch imports."
        ),
        is_active=True,
    )
    db.add(source)
    db.commit()
    db.refresh(source)
    return source


def run_batch_enrichment(
    db: Session,
    payload: BatchEnrichmentRequest,
) -> BatchEnrichmentReport:
    """Execute a controlled, idempotent, provenance-tracked batch enrichment run."""
    default_source_ref = payload.source_reference or "batch:company_profile_enrichment"
    if payload.csv_content is not None:
        records, submitted_rows = _parse_enrichment_csv(
            payload.csv_content, default_source_ref, payload.limit
        )
        input_format = "csv"
    else:
        records = list(payload.records)
        submitted_rows = [r.model_dump(mode="json", exclude_unset=True) for r in records]
        input_format = "json"
    if not records:
        raise ValidationDomainError("enrichment batch contains zero records")

    distinct_sources = {r.classification_source for r in records}
    if len(distinct_sources) > 1:
        raise ValidationDomainError(
            "mixed classification_source values in a single batch are not permitted; "
            f"got {sorted(distinct_sources)}"
        )

    source = _resolve_classification_source_for_batch(
        db,
        data_source_id=payload.data_source_id,
        dry_run=payload.dry_run,
    )

    raw_batch_text = payload.csv_content or json.dumps(
        [r.model_dump(mode="json") for r in records],
        sort_keys=True,
    )
    checksum = compute_sha256(raw_batch_text)
    now_utc = datetime.now(UTC)
    batch_id = uuid4()

    # Prevent duplicate re-processing of identical batch payloads when not dry-run
    if not payload.dry_run and source is not None:
        existing_retrieval = db.scalars(
            select(SourceRetrieval).where(
                SourceRetrieval.data_source_id == source.id,
                SourceRetrieval.payload_checksum == checksum,
                SourceRetrieval.retrieval_status.in_(["succeeded", "partial"]),
            )
        ).first()
        if existing_retrieval is not None:
            prior_batch_norm = db.scalars(
                select(NormalizedRecord).where(
                    NormalizedRecord.retrieval_id == existing_retrieval.id,
                    NormalizedRecord.record_domain == "company_enrichment_batch",
                )
            ).first()
            if prior_batch_norm is not None:
                prior_data = prior_batch_norm.normalized_data_json or {}
                return BatchEnrichmentReport(
                    batch_id=UUID(prior_data["batch_id"]),
                    dry_run=False,
                    duplicate_retrieval_skipped=True,
                    data_source_id=source.id,
                    retrieval_id=existing_retrieval.id,
                    raw_payload_id=prior_batch_norm.raw_payload_id,
                    payload_checksum=checksum,
                    total_records=prior_data.get("total_records", len(records)),
                    processed_count=0,
                    accepted_count=prior_data.get("accepted_count", 0),
                    awaiting_review_count=prior_data.get("awaiting_review_count", 0),
                    unsupported_count=prior_data.get("unsupported_count", 0),
                    ambiguous_count=prior_data.get("ambiguous_count", 0),
                    unchanged_count=len(records),
                    skipped_protected_count=prior_data.get("skipped_protected_count", 0),
                    rejected_count=prior_data.get("rejected_count", 0),
                    assigned_templates_count=0,
                    items=[],
                    created_at=now_utc,
                )

    # Bulk-load lookups (zero N+1 queries)
    companies_by_id = {c.id: c for c in db.scalars(select(Company)).all()}
    isin_to_company = {
        ii.isin: ii.company_id for ii in db.scalars(select(IsinIssuer)).all()
    }
    sec_stmt = select(Security)
    if payload.exchange is not None:
        sec_stmt = sec_stmt.where(Security.exchange == payload.exchange)
    symbol_to_companies: dict[str, set[UUID]] = {}
    for sec in db.scalars(sec_stmt).all():
        symbol_to_companies.setdefault(sec.symbol.upper(), set()).add(sec.company_id)

    latest_cls = _latest_classification_map(db)
    active_assignments = {
        a.company_id: a
        for a in db.scalars(
            select(SectorTemplateAssignment).where(SectorTemplateAssignment.is_current.is_(True))
        ).all()
    }

    # Detect in-batch conflicting records for the same resolved company
    batch_seen_cls: dict[UUID, tuple[str | None, str | None]] = {}
    conflicting_company_ids: set[UUID] = set()
    resolved_company_ids: list[UUID | None] = []
    for rec in records:
        cid: UUID | None = None
        if rec.company_id is not None:
            cid = rec.company_id if rec.company_id in companies_by_id else None
        elif rec.isin is not None:
            cid = isin_to_company.get(rec.isin.strip().upper())
        elif rec.symbol is not None:
            sym_matches = symbol_to_companies.get(rec.symbol.strip().upper(), set())
            if len(sym_matches) == 1:
                cid = next(iter(sym_matches))
        resolved_company_ids.append(cid)
        if cid is not None:
            sig = (_clean(rec.sector), _clean(rec.industry))
            name_ok = (
                rec.legal_name is None
                or rec.legal_name.strip().lower() == companies_by_id[cid].legal_name.strip().lower()
            )
            if (sig[0] or sig[1]) and name_ok:
                if cid in batch_seen_cls and batch_seen_cls[cid] != sig:
                    conflicting_company_ids.add(cid)
                else:
                    batch_seen_cls[cid] = sig

    retrieval: SourceRetrieval | None = None
    raw_payload: RawPayload | None = None
    if not payload.dry_run:
        assert source is not None
        retrieval = SourceRetrieval(
            data_source_id=source.id,
            retrieved_at=now_utc,
            published_at=None,
            retrieval_status="succeeded",
            source_reference=default_source_ref,
            payload_checksum=checksum,
            metadata_json={"workflow": "company_enrichment_batch", "batch_id": str(batch_id)},
        )
        db.add(retrieval)
        db.flush()

        raw_payload = RawPayload(
            retrieval_id=retrieval.id,
            content_type="text/csv" if payload.csv_content is not None else "application/json",
            raw_content=raw_batch_text,
            payload_checksum=checksum,
            byte_size=len(raw_batch_text.encode("utf-8")),
        )
        db.add(raw_payload)
        db.flush()

    items: list[BatchEnrichmentItemResult] = []
    accepted_count = 0
    awaiting_review_count = 0
    unsupported_count = 0
    ambiguous_count = 0
    unchanged_count = 0
    skipped_protected_count = 0
    rejected_count = 0
    assigned_templates_count = 0
    processed_companies: set[UUID] = set()

    for idx, (rec, submitted_row, cid) in enumerate(
        zip(records, submitted_rows, resolved_company_ids, strict=True), start=1
    ):
        if cid is None:
            rejected_count += 1
            items.append(
                BatchEnrichmentItemResult(
                    row_number=idx,
                    company_id=rec.company_id,
                    isin=rec.isin,
                    symbol=rec.symbol,
                    status="rejected",
                    reason="unable to resolve unique company from company_id, ISIN, or symbol",
                )
            )
            continue

        company = companies_by_id[cid]
        if rec.isin is not None:
            mapped_cid = isin_to_company.get(rec.isin.strip().upper())
            if mapped_cid is not None and mapped_cid != cid:
                rejected_count += 1
                items.append(
                    BatchEnrichmentItemResult(
                        row_number=idx,
                        company_id=cid,
                        isin=rec.isin,
                        symbol=rec.symbol,
                        status="rejected",
                        reason=f"ISIN {rec.isin} belongs to a different company",
                    )
                )
                continue

        if rec.legal_name is not None:
            if rec.legal_name.strip().lower() != company.legal_name.strip().lower():
                rejected_count += 1
                items.append(
                    BatchEnrichmentItemResult(
                        row_number=idx,
                        company_id=cid,
                        isin=rec.isin,
                        symbol=rec.symbol,
                        status="rejected",
                        reason=(
                            f"legal_name mismatch: expected '{company.legal_name}', "
                            f"got '{rec.legal_name}'"
                        ),
                    )
                )
                continue

        if cid in conflicting_company_ids:
            if cid in processed_companies:
                rejected_count += 1
                items.append(
                    BatchEnrichmentItemResult(
                        row_number=idx,
                        company_id=cid,
                        isin=rec.isin,
                        symbol=rec.symbol,
                        status="rejected",
                        reason="duplicate conflicting record in batch",
                    )
                )
                continue
            processed_companies.add(cid)
            ambiguous_count += 1
            items.append(
                BatchEnrichmentItemResult(
                    row_number=idx,
                    company_id=cid,
                    isin=rec.isin,
                    symbol=rec.symbol,
                    status="ambiguous",
                    onboarding_state="classification_awaiting_review",
                    reason="conflicting sector/industry records within batch; requires review",
                )
            )
            continue

        if cid in processed_companies:
            unchanged_count += 1
            items.append(
                BatchEnrichmentItemResult(
                    row_number=idx,
                    company_id=cid,
                    isin=rec.isin,
                    symbol=rec.symbol,
                    status="unchanged",
                    reason="duplicate identical record in batch skipped",
                )
            )
            continue
        processed_companies.add(cid)

        sector = _clean(rec.sector)
        industry = _clean(rec.industry)
        if not sector and not industry:
            rejected_count += 1
            items.append(
                BatchEnrichmentItemResult(
                    row_number=idx,
                    company_id=cid,
                    isin=rec.isin,
                    symbol=rec.symbol,
                    status="rejected",
                    onboarding_state="classification_pending",
                    reason="missing sector and industry",
                )
            )
            continue

        existing_cls = latest_cls.get(cid)
        if (
            existing_cls is not None
            and existing_cls.get("classification_status") == "verified"
            and existing_cls.get("review_status") == "analyst_reviewed"
            and not payload.allow_overwrite_verified
        ):
            skipped_protected_count += 1
            items.append(
                BatchEnrichmentItemResult(
                    row_number=idx,
                    company_id=cid,
                    isin=rec.isin,
                    symbol=rec.symbol,
                    status="skipped_protected",
                    onboarding_state="research_ready"
                    if cid in active_assignments
                    else "template_assignment_pending",
                    applicable_template_id=existing_cls.get("applicable_template_id"),
                    reason="existing analyst-reviewed verified classification preserved",
                )
            )
            continue

        eff_date = rec.effective_date or now_utc.date()
        # Every CSV/JSON batch-imported classification must enter analyst review.
        # Caller-supplied classification_source, require_review=False, or auto_assign_template=True
        # cannot establish approval or bypass the explicit company review workflow.
        matched_id, is_ambiguous = _match_exact_templates(sector, industry)

        if is_ambiguous:
            cls_status = "ambiguous"
            rev_status = "pending_review"
            item_status: Any = "ambiguous"
            onboarding_state: OnboardingState = "classification_awaiting_review"
            ambiguous_count += 1
        elif matched_id is not None:
            cls_status = "awaiting_review"
            rev_status = "pending_review"
            item_status = "awaiting_review"
            onboarding_state = "classification_awaiting_review"
            awaiting_review_count += 1
        else:
            cls_status = "unsupported"
            rev_status = "pending_review"
            item_status = "unsupported"
            onboarding_state = "unsupported_classification"
            unsupported_count += 1

        if (
            not payload.dry_run
            and source is not None
            and retrieval is not None
            and raw_payload is not None
        ):
            company.sector = sector
            company.industry = industry
            row_raw_evidence = json.dumps(submitted_row, sort_keys=True)
            norm_data = {
                "company_id": str(cid),
                "sector": sector,
                "industry": industry,
                "classification_status": cls_status,
                "review_status": rev_status,
                "classification_source": "batch_import",
                "submitted_classification_source": rec.classification_source,
                "effective_date": eff_date.isoformat(),
                "reviewed_by": None,
                "review_notes": rec.source_classification_text,
                "source_classification_text": rec.source_classification_text,
                "source_input_format": input_format,
                "source_row_number": idx,
                "submitted_record": submitted_row,
                "source_row_raw": row_raw_evidence,
                "batch_raw_payload_id": str(raw_payload.id),
                "applicable_template_id": matched_id,
                "batch_id": str(batch_id),
            }
            db.add(
                NormalizedRecord(
                    data_source_id=source.id,
                    retrieval_id=retrieval.id,
                    raw_payload_id=raw_payload.id,
                    security_id=None,
                    record_domain="company_classification",
                    transformation_id="company_classification.v1",
                    transformed_at=now_utc,
                    normalization_status="normalized",
                    normalized_data_json=norm_data,
                    notes=rec.source_reference,
                )
            )
            _deactivate_current_assignments(db, cid)

        items.append(
            BatchEnrichmentItemResult(
                row_number=idx,
                company_id=cid,
                isin=rec.isin,
                symbol=rec.symbol,
                status=item_status,
                onboarding_state=onboarding_state,
                applicable_template_id=matched_id,
            )
        )

    report = BatchEnrichmentReport(
        batch_id=batch_id,
        dry_run=payload.dry_run,
        duplicate_retrieval_skipped=False,
        data_source_id=source.id if source else None,
        retrieval_id=retrieval.id if retrieval else None,
        raw_payload_id=raw_payload.id if raw_payload else None,
        payload_checksum=checksum,
        total_records=len(records),
        processed_count=len(records),
        accepted_count=accepted_count,
        awaiting_review_count=awaiting_review_count,
        unsupported_count=unsupported_count,
        ambiguous_count=ambiguous_count,
        unchanged_count=unchanged_count,
        skipped_protected_count=skipped_protected_count,
        rejected_count=rejected_count,
        assigned_templates_count=assigned_templates_count,
        items=items,
        created_at=now_utc,
    )

    if (
        not payload.dry_run
        and source is not None
        and retrieval is not None
        and raw_payload is not None
    ):
        has_failures = rejected_count > 0
        retrieval.retrieval_status = (
            "partial"
            if has_failures and (accepted_count + awaiting_review_count + unsupported_count) > 0
            else ("failed" if has_failures and len(records) == rejected_count else "succeeded")
        )
        if retrieval.retrieval_status == "failed":
            retrieval.error_detail = f"All {rejected_count} record(s) rejected during validation."
        retrieval.metadata_json = {
            "workflow": "company_enrichment_batch",
            "batch_id": str(batch_id),
            "total_records": len(records),
            "accepted_count": accepted_count,
            "awaiting_review_count": awaiting_review_count,
            "rejected_count": rejected_count,
        }
        db.add(
            NormalizedRecord(
                data_source_id=source.id,
                retrieval_id=retrieval.id,
                raw_payload_id=raw_payload.id,
                security_id=None,
                record_domain="company_enrichment_batch",
                transformation_id="company_enrichment_batch.v1",
                transformed_at=now_utc,
                normalization_status="normalized" if not has_failures else "partial",
                normalized_data_json=report.model_dump(mode="json"),
                notes=f"Batch enrichment {batch_id}",
            )
        )
        db.commit()

    return report


def list_enrichment_batches(db: Session, *, limit: int = 20) -> list[BatchEnrichmentSummary]:
    """List persisted batch enrichment runs newest-first."""
    stmt = (
        select(NormalizedRecord)
        .where(
            NormalizedRecord.record_domain == "company_enrichment_batch",
            NormalizedRecord.transformation_id == "company_enrichment_batch.v1",
        )
        .order_by(NormalizedRecord.transformed_at.desc(), NormalizedRecord.created_at.desc())
        .limit(limit)
    )
    summaries: list[BatchEnrichmentSummary] = []
    for rec in db.scalars(stmt).all():
        data = rec.normalized_data_json or {}
        summaries.append(
            BatchEnrichmentSummary(
                batch_id=UUID(data["batch_id"]),
                dry_run=bool(data.get("dry_run", False)),
                payload_checksum=str(data.get("payload_checksum", "")),
                total_records=int(data.get("total_records", 0)),
                accepted_count=int(data.get("accepted_count", 0)),
                awaiting_review_count=int(data.get("awaiting_review_count", 0)),
                unsupported_count=int(data.get("unsupported_count", 0)),
                ambiguous_count=int(data.get("ambiguous_count", 0)),
                rejected_count=int(data.get("rejected_count", 0)),
                assigned_templates_count=int(data.get("assigned_templates_count", 0)),
                created_at=datetime.fromisoformat(str(data["created_at"])),
            )
        )
    return summaries


def get_enrichment_batch(db: Session, batch_id: UUID) -> BatchEnrichmentReport:
    """Retrieve a persisted batch enrichment report by batch_id."""
    stmt = select(NormalizedRecord).where(
        NormalizedRecord.record_domain == "company_enrichment_batch",
        NormalizedRecord.transformation_id == "company_enrichment_batch.v1",
    )
    for rec in db.scalars(stmt).all():
        data = rec.normalized_data_json or {}
        if data.get("batch_id") == str(batch_id):
            return BatchEnrichmentReport.model_validate(data)
    raise NotFoundError(f"enrichment batch {batch_id} not found")


def _evaluate_company_readiness(
    db: Session,
    *,
    company: Company,
    onboarding_state: OnboardingState,
    template_id: str | None,
    blocking_reason: str | None,
    target_security_id: UUID | None = None,
    as_of_date: date | None = None,
    reporting_basis: str | None = None,
) -> tuple[str, list[str]]:
    """Shared evidence-based readiness evaluator for profile and universe coverage endpoints."""
    from app.financials.models import FinancialPeriod
    from app.market_data.models import MarketObservation
    from app.quality import rules as quality_rules
    from app.quality.models import ValidationResult
    from app.ratios.models import RatioResult
    from app.sector_templates.catalogue import METRIC_REGISTRY, TEMPLATE_CATALOGUE
    from app.valuations.models import ValuationRun

    resolved_date = as_of_date or datetime.now(UTC).date()
    if (
        onboarding_state != "research_ready"
        or not template_id
        or template_id not in TEMPLATE_CATALOGUE
    ):
        return "blocked", [
            blocking_reason
            or "classification_gate: Company classification and template assignment are not ready."
        ]

    defn = TEMPLATE_CATALOGUE[template_id]
    current_assignments = list(
        db.scalars(
            select(SectorTemplateAssignment).where(
                SectorTemplateAssignment.company_id == company.id,
                SectorTemplateAssignment.is_current.is_(True),
            )
        ).all()
    )
    if not current_assignments:
        return "blocked", [
            "missing_template_assignment: Company has no active sector template assignment."
        ]
    if len(current_assignments) > 1:
        return "blocked", [
            "ambiguous_template_assignment: Company has multiple active sector template "
            "assignments."
        ]
    active_assignment = current_assignments[0]
    if active_assignment.template_id != template_id:
        return "blocked", [
            "mismatched_template_assignment: Active template assignment "
            f"'{active_assignment.template_id}' does not match resolved template '{template_id}'."
        ]
    reasons: list[str] = []

    # 1. Target security resolution (must belong to company)
    company_sec_ids = list(
        db.scalars(select(Security.id).where(Security.company_id == company.id)).all()
    )
    if target_security_id is not None:
        if target_security_id not in company_sec_ids:
            raise NotFoundError(
                f"security {target_security_id} does not belong to company {company.id}"
            )
        scoped_sec_ids = [target_security_id]
    else:
        scoped_sec_ids = company_sec_ids

    # 2. Eligible financial period on or before as_of_date with verified publication & basis
    periods = list(
        db.scalars(
            select(FinancialPeriod)
            .where(FinancialPeriod.company_id == company.id)
            .order_by(FinancialPeriod.period_end.desc(), FinancialPeriod.created_at.desc())
        ).all()
    )
    temporally_eligible = [
        p
        for p in periods
        if p.period_end <= resolved_date
        and p.published_at is not None
        and p.published_at.date() <= resolved_date
    ]
    if reporting_basis is not None:
        allowed_bases = (
            (reporting_basis,) if reporting_basis in defn.supported_reporting_bases else ()
        )
    else:
        allowed_bases = defn.supported_reporting_bases

    basis_compatible = [p for p in temporally_eligible if p.reporting_basis in allowed_bases]
    eligible_period: FinancialPeriod | None = None
    if basis_compatible:
        if reporting_basis is None:
            preferred = [
                p for p in basis_compatible if p.reporting_basis == defn.preferred_reporting_basis
            ]
            eligible_period = preferred[0] if preferred else basis_compatible[0]
        else:
            eligible_period = basis_compatible[0]

    if eligible_period is None:
        if temporally_eligible:
            reasons.append(
                "incompatible_reporting_basis: No eligible financial period matches the "
                "required reporting basis."
            )
        elif any(p.period_end <= resolved_date and p.published_at is None for p in periods):
            reasons.append(
                "missing_financial_publication_date: Financial period published_at is missing."
            )
        elif any(
            p.period_end <= resolved_date
            and p.published_at is not None
            and p.published_at.date() > resolved_date
            for p in periods
        ):
            reasons.append(
                "future_financial_publication_date: Financial period published_at is after "
                "as_of_date."
            )
        else:
            reasons.append(
                "missing_financial_period: No eligible financial period on or before as_of_date."
            )
    else:
        # 3. Complete provenance check on financial period
        fin_src = db.get(DataSource, eligible_period.data_source_id)
        fin_ret = db.get(SourceRetrieval, eligible_period.retrieval_id)
        fin_raw = db.scalar(
            select(RawPayload).where(RawPayload.retrieval_id == eligible_period.retrieval_id)
        )
        fin_norm = db.get(NormalizedRecord, eligible_period.normalized_record_id)

        if fin_src is None:
            reasons.append(
                "missing_data_source: Financial period DataSource record is missing."
            )
        elif fin_src.licensing_status == "prohibited":
            reasons.append(
                "prohibited_licensing: Financial period DataSource licensing is prohibited."
            )
        elif fin_src.licensing_status != "permitted":
            reasons.append(
                "unpermitted_licensing: Financial period DataSource licensing is "
                f"'{fin_src.licensing_status}', expected 'permitted'."
            )

        if fin_ret is None:
            reasons.append(
                "missing_source_retrieval: Financial period SourceRetrieval record is missing."
            )
        else:
            if fin_src is not None and fin_ret.data_source_id != fin_src.id:
                reasons.append(
                    "mismatched_source_retrieval: Financial period retrieval belongs to a "
                    "different DataSource."
                )
            if fin_ret.retrieval_status != "succeeded":
                reasons.append(
                    "failed_source_retrieval: Financial period retrieval status is "
                    f"'{fin_ret.retrieval_status}'."
                )

        if fin_raw is None or fin_norm is None:
            reasons.append(
                "missing_evidence_records: Financial period RawPayload or NormalizedRecord "
                "is missing."
            )
        elif fin_src is not None and fin_ret is not None and (
            fin_norm.data_source_id != fin_src.id
            or fin_norm.retrieval_id != fin_ret.id
            or fin_norm.raw_payload_id != fin_raw.id
            or fin_norm.normalization_status != "normalized"
        ):
            reasons.append(
                "inconsistent_evidence_records: Financial period NormalizedRecord does not "
                "match its DataSource, SourceRetrieval, and RawPayload."
            )

        # 4. Required template line items
        present_items = {
            (li.statement_type, li.metric_key)
            for li in eligible_period.line_items
            if li.reported_value is not None
        }
        missing_items: list[str] = []
        for metric_id in defn.required_metrics:
            spec = METRIC_REGISTRY.get(metric_id)
            if spec and spec.source_kind == "line_item":
                for stmt_type, key in spec.required_line_items:
                    if (stmt_type, key) not in present_items:
                        missing_items.append(f"{stmt_type}.{key}")
        if missing_items:
            reasons.append(
                "missing_required_line_items: Missing template line items: "
                + ", ".join(sorted(missing_items))
            )

        # 5. Complete financial quality validation (fin_quality.v1)
        val_results = list(
            db.scalars(
                select(ValidationResult).where(
                    ValidationResult.rule_set_id == quality_rules.RULE_SET_ID,
                    ValidationResult.entity_type == "financial_period",
                    ValidationResult.entity_id == eligible_period.id,
                    ValidationResult.financial_period_id == eligible_period.id,
                    ValidationResult.company_id == company.id,
                )
            ).all()
        )
        by_rule = {r.rule_id: r for r in val_results}
        missing_rules = [
            rid for rid in quality_rules.REQUIRED_PERIOD_RULE_IDS if rid not in by_rule
        ]
        if any(r.severity == "error" and r.status != "passed" for r in val_results):
            reasons.append(
                "failed_quality_validation: Financial period has non-passing T10 error-level "
                "quality checks."
            )
        if missing_rules:
            reasons.append(
                "missing_quality_validation: Incomplete T10 fin_quality.v1 coverage; missing "
                "required rules: " + ", ".join(missing_rules)
            )
        req_statuses = [
            by_rule[rid].status
            for rid in quality_rules.REQUIRED_PERIOD_RULE_IDS
            if rid in by_rule
        ]
        if any(s == "failed" for s in req_statuses):
            reasons.append(
                "failed_quality_validation: Required T10 fin_quality.v1 rule failed."
            )
        elif any(s == "insufficient_data" for s in req_statuses):
            reasons.append(
                "insufficient_quality_validation: Required T10 fin_quality.v1 rule has "
                "insufficient_data."
            )

        # 6. Calculated ratio results
        calc_ratios = (
            db.scalar(
                select(func.count(RatioResult.id)).where(
                    RatioResult.financial_period_id == eligible_period.id,
                    RatioResult.status == "calculated",
                )
            )
            or 0
        )
        if calc_ratios == 0:
            reasons.append(
                "missing_ratio_results: No calculated fundamental ratios for the financial period."
            )

    # 7. Market data & freshness (strictly scoped to company/target security)
    latest_obs: MarketObservation | None = None
    if not scoped_sec_ids:
        reasons.append("missing_market_observations: Company has no registered securities.")
    else:
        latest_obs = db.scalars(
            select(MarketObservation)
            .where(
                MarketObservation.security_id.in_(scoped_sec_ids),
                MarketObservation.adjustment_policy == "unadjusted",
                MarketObservation.trading_date <= resolved_date,
            )
            .order_by(MarketObservation.trading_date.desc())
        ).first()
        if latest_obs is None:
            reasons.append(
                "missing_market_observations: No unadjusted market observations on or before "
                "as_of_date for the target security."
            )
        elif (resolved_date - latest_obs.trading_date).days > 10:
            reasons.append(
                f"stale_market_observations: Latest market observation ({latest_obs.trading_date}) "
                f"is more than 10 days older than as_of_date ({resolved_date})."
            )

    # 8. Compatible calculated valuation run (company + security + period + template + price + pub)
    if eligible_period is None or latest_obs is None:
        reasons.append(
            "missing_compatible_valuation: Cannot verify valuation without eligible financial "
            "period and market observations."
        )
    else:
        expected_sec_id = target_security_id or latest_obs.security_id
        allowed_methods = {
            m.method_id for m in defn.valuation_methods if m.suitability != "unsuitable"
        }
        val_runs = list(
            db.scalars(
                select(ValuationRun).where(
                    ValuationRun.company_id == company.id,
                    ValuationRun.status == "calculated",
                    ValuationRun.financial_period_id == eligible_period.id,
                    ValuationRun.security_id == expected_sec_id,
                )
            ).all()
        )
        obs_dates = set(
            db.scalars(
                select(MarketObservation.trading_date).where(
                    MarketObservation.security_id == expected_sec_id,
                    MarketObservation.adjustment_policy == "unadjusted",
                    MarketObservation.trading_date <= resolved_date,
                )
            ).all()
        )
        tmpl_ok = [
            v
            for v in val_runs
            if v.template_id == template_id
            and v.template_assignment_id == active_assignment.id
            and v.method_id in allowed_methods
            and v.suitability_tier != "unsuitable"
        ]
        pub_ok = [
            v
            for v in tmpl_ok
            if v.valuation_date <= resolved_date
            and (resolved_date - v.valuation_date).days <= 365
            and v.published_at is not None
            and v.published_at.date() <= resolved_date
        ]
        policy_ok = [v for v in pub_ok if v.adjustment_policy == "unadjusted"]
        price_ok = [
            v
            for v in policy_ok
            if v.price_date is not None
            and v.price_date <= v.valuation_date
            and v.price_date <= resolved_date
            and (resolved_date - v.price_date).days <= 10
            and v.price_date in obs_dates
        ]
        if not val_runs:
            reasons.append(
                "missing_compatible_valuation: No calculated valuation run matching the target "
                "security and financial period."
            )
        elif not tmpl_ok:
            reasons.append(
                "incompatible_valuation_template_or_method: Valuation run does not match the "
                "active sector template, assignment, or suitable valuation method."
            )
        elif not pub_ok:
            reasons.append(
                "invalid_valuation_publication_date: Valuation run has missing or future "
                "published_at relative to as_of_date."
            )
        elif not policy_ok:
            reasons.append(
                "incompatible_valuation_adjustment_policy: Valuation run must use 'unadjusted' "
                "adjustment_policy to match unadjusted market observations."
            )
        elif not price_ok:
            reasons.append(
                "stale_or_incompatible_valuation_price_date: Valuation run price_date is "
                "missing, stale, future-dated, or lacks a matching unadjusted market observation."
            )

    if reasons:
        return "partial_eligible", reasons
    return "complete_eligible", []


def get_company_research_profile(
    db: Session,
    company_id: UUID,
    *,
    security_id: UUID | None = None,
    as_of_date: date | None = None,
    reporting_basis: str | None = None,
) -> CompanyResearchProfileRead:
    """Return unified company classification, upstream data coverage, and report readiness."""
    from app.financials.models import FinancialPeriod
    from app.frameworks.models import FrameworkAssessmentRun
    from app.growth.models import GrowthResult
    from app.market_data.models import MarketObservation
    from app.ratios.models import RatioResult
    from app.reports.models import ResearchReportRun
    from app.risks.models import RiskAssessmentRun
    from app.securities.classification import get_company_classification
    from app.technicals.models import TechnicalIndicatorResult
    from app.valuations.models import ValuationRun

    company = db.get(Company, company_id)
    if company is None:
        raise NotFoundError(f"company {company_id} not found")
    cls_read = get_company_classification(db, company_id)

    periods = list(
        db.scalars(select(FinancialPeriod).where(FinancialPeriod.company_id == company_id)).all()
    )
    latest_period_end = max((p.period_end for p in periods), default=None)
    reporting_bases = sorted({p.reporting_basis for p in periods})

    security_ids = list(
        db.scalars(select(Security.id).where(Security.company_id == company_id)).all()
    )
    scoped_sec_ids = [security_id] if security_id is not None else security_ids
    if scoped_sec_ids:
        obs_count = (
            db.scalar(
                select(func.count(MarketObservation.id)).where(
                    MarketObservation.security_id.in_(scoped_sec_ids)
                )
            )
            or 0
        )
        latest_trading_date = db.scalar(
            select(func.max(MarketObservation.trading_date)).where(
                MarketObservation.security_id.in_(scoped_sec_ids)
            )
        )
        tech_count = (
            db.scalar(
                select(func.count(TechnicalIndicatorResult.id)).where(
                    TechnicalIndicatorResult.security_id.in_(scoped_sec_ids)
                )
            )
            or 0
        )
    else:
        obs_count = 0
        latest_trading_date = None
        tech_count = 0

    period_ids = [p.id for p in periods]
    ratio_count = (
        db.scalar(
            select(func.count(RatioResult.id)).where(RatioResult.financial_period_id.in_(period_ids))
        )
        or 0
        if period_ids
        else 0
    )
    growth_count = (
        db.scalar(
            select(func.count(GrowthResult.id)).where(GrowthResult.company_id == company_id)
        )
        or 0
    )
    val_runs = list(
        db.scalars(select(ValuationRun).where(ValuationRun.company_id == company_id)).all()
    )
    eligible_val_count = sum(1 for v in val_runs if v.status == "calculated")
    risk_count = (
        db.scalar(
            select(func.count(RiskAssessmentRun.id)).where(
                RiskAssessmentRun.company_id == company_id
            )
        )
        or 0
    )
    fw_count = (
        db.scalar(
            select(func.count(FrameworkAssessmentRun.id)).where(
                FrameworkAssessmentRun.company_id == company_id
            )
        )
        or 0
    )
    report_count = (
        db.scalar(
            select(func.count(ResearchReportRun.id)).where(
                ResearchReportRun.company_id == company_id
            )
        )
        or 0
    )

    data_cov = CompanyDataCoverageRead(
        financial_periods_count=len(periods),
        latest_period_end=latest_period_end,
        reporting_bases=reporting_bases,
        market_observations_count=obs_count,
        latest_trading_date=latest_trading_date,
        ratio_results_count=ratio_count,
        growth_results_count=growth_count,
        technical_indicators_count=tech_count,
        valuation_runs_count=len(val_runs),
        eligible_valuation_runs_count=eligible_val_count,
        risk_assessment_runs_count=risk_count,
        framework_assessment_runs_count=fw_count,
        research_report_runs_count=report_count,
    )

    expected_outcome, notes = _evaluate_company_readiness(
        db,
        company=company,
        onboarding_state=cls_read.onboarding_state,
        template_id=cls_read.applicable_template_id,
        blocking_reason=cls_read.blocking_reason,
        target_security_id=security_id,
        as_of_date=as_of_date,
        reporting_basis=reporting_basis,
    )

    return CompanyResearchProfileRead(
        classification=cls_read,
        data_coverage=data_cov,
        expected_report_outcome=expected_outcome,  # type: ignore[arg-type]
        report_readiness_notes=notes,
    )


def get_research_coverage_report(
    db: Session,
    *,
    as_of_date: date | None = None,
) -> ResearchCoverageReportRead:
    """Generate a reproducible coverage report across the entire persisted security master."""
    from app.financials.models import FinancialPeriod
    from app.market_data.models import MarketObservation

    resolved_date = as_of_date or datetime.now(UTC).date()
    companies = list(db.scalars(select(Company)).all())
    total_securities = db.scalar(select(func.count(Security.id))) or 0
    resolved_company_ids = set(db.scalars(select(IsinIssuer.company_id).distinct()).all())
    fin_company_ids = set(db.scalars(select(FinancialPeriod.company_id).distinct()).all())
    mkt_company_ids = set(
        db.scalars(
            select(Security.company_id)
            .distinct()
            .join(MarketObservation, MarketObservation.security_id == Security.id)
        ).all()
    )

    active_assignments = {
        a.company_id: a
        for a in db.scalars(
            select(SectorTemplateAssignment).where(SectorTemplateAssignment.is_current.is_(True))
        ).all()
    }
    latest_cls = _latest_classification_map(db)

    classified_companies = 0
    awaiting_review_companies = 0
    companies_with_applicable_template = 0
    complete_eligible = 0
    partial_eligible = 0
    blocked = 0
    breakdown: dict[str, dict[str, int]] = {}

    for company in companies:
        if company.sector or company.industry:
            classified_companies += 1
        cls_data = latest_cls.get(company.id)
        active_assign = active_assignments.get(company.id)
        cls_status, onboarding_state = _evaluate_company_state(company, cls_data, active_assign)

        if cls_status == "awaiting_review":
            awaiting_review_companies += 1

        matched_id, _ = _match_exact_templates(company.sector, company.industry)
        template_key = (
            active_assign.template_id
            if active_assign is not None
            else (matched_id or "unassigned")
        )
        if template_key != "unassigned":
            companies_with_applicable_template += 1

        bucket = breakdown.setdefault(
            template_key,
            {
                "companies_count": 0,
                "research_ready_count": 0,
                "with_financials_count": 0,
                "with_market_data_count": 0,
            },
        )
        bucket["companies_count"] += 1
        if company.id in fin_company_ids:
            bucket["with_financials_count"] += 1
        if company.id in mkt_company_ids:
            bucket["with_market_data_count"] += 1

        if onboarding_state == "research_ready":
            bucket["research_ready_count"] += 1
            outcome, _ = _evaluate_company_readiness(
                db,
                company=company,
                onboarding_state=onboarding_state,
                template_id=template_key if template_key != "unassigned" else None,
                blocking_reason=None,
                target_security_id=None,
                as_of_date=resolved_date,
            )
            if outcome == "complete_eligible":
                complete_eligible += 1
            elif outcome == "partial_eligible":
                partial_eligible += 1
            else:
                blocked += 1
        else:
            blocked += 1

    return ResearchCoverageReportRead(
        total_searchable_companies=len(companies),
        total_searchable_securities=total_securities,
        companies_with_resolved_identity=len(resolved_company_ids),
        classified_companies=classified_companies,
        awaiting_review_companies=awaiting_review_companies,
        companies_with_applicable_template=companies_with_applicable_template,
        companies_with_financial_data=len(fin_company_ids),
        companies_with_market_data=len(mkt_company_ids),
        complete_report_eligible_companies=complete_eligible,
        partial_report_eligible_companies=partial_eligible,
        legitimately_blocked_companies=blocked,
        by_template=[
            TemplateBreakdownRead(template_id=tid, **counts)
            for tid, counts in sorted(breakdown.items())
        ],
    )
