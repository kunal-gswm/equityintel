"""API routes for company and security master operations."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.securities import classification, enrichment, ingestion, service
from app.securities.schemas import (
    BatchEnrichmentReport,
    BatchEnrichmentRequest,
    BatchEnrichmentSummary,
    ClassificationCoverageRead,
    ClassificationQueueFilter,
    ClassificationReviewQueueResponse,
    CompanyClassificationRead,
    CompanyClassificationReviewRequest,
    CompanyClassificationUpsertRequest,
    CompanyCreate,
    CompanyRead,
    CompanyResearchProfileRead,
    EnrichmentPreviewResponse,
    ExchangeCode,
    ResearchCoverageReportRead,
    SecurityCreate,
    SecurityDetailRead,
    SecurityMasterCoverageRead,
    SecurityMasterIngestionReport,
    SecurityMasterIngestRequest,
    SecurityRead,
    SecuritySearchResponse,
    SymbolChangeCreate,
)

router = APIRouter(prefix="/api/v1/securities", tags=["securities"])

DbSession = Annotated[Session, Depends(get_db)]


def _raise_http(exc: service.DomainError) -> None:
    if isinstance(exc, service.NotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, service.ConflictError):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if isinstance(exc, service.ValidationDomainError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/search", response_model=SecuritySearchResponse)
def search_securities(
    db: DbSession,
    q: Annotated[str, Query(min_length=1, max_length=120)],
) -> SecuritySearchResponse:
    """Search securities by company name, symbol, BSE code, or ISIN."""
    return service.search_securities(db, q)


@router.get("/coverage", response_model=SecurityMasterCoverageRead)
def get_security_coverage(db: DbSession) -> SecurityMasterCoverageRead:
    """Return aggregate coverage statistics for the persisted security master."""
    return ingestion.get_security_master_coverage(db)


@router.get("/classification-coverage", response_model=ClassificationCoverageRead)
def get_classification_coverage_endpoint(db: DbSession) -> ClassificationCoverageRead:
    """Return aggregate company classification and research-readiness coverage counts."""
    return enrichment.get_classification_coverage(db)


@router.get("/research-coverage-report", response_model=ResearchCoverageReportRead)
def get_research_coverage_report_endpoint(
    db: DbSession,
    as_of_date: Annotated[date | None, Query()] = None,
) -> ResearchCoverageReportRead:
    """Return reproducible end-to-end research coverage report across the security master."""
    return enrichment.get_research_coverage_report(db, as_of_date=as_of_date)


@router.get("/enrichment/preview", response_model=EnrichmentPreviewResponse)
def preview_enrichment_endpoint(
    db: DbSession,
    exchange: Annotated[ExchangeCode | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> EnrichmentPreviewResponse:
    """Preview bounded list of companies eligible for profile enrichment."""
    return enrichment.preview_enrichment_candidates(db, exchange=exchange, limit=limit)


@router.post(
    "/enrichment/batches",
    response_model=BatchEnrichmentReport,
    status_code=status.HTTP_201_CREATED,
)
def run_batch_enrichment_endpoint(
    payload: BatchEnrichmentRequest,
    db: DbSession,
) -> BatchEnrichmentReport:
    """Execute a controlled, bounded batch company-profile enrichment run."""
    try:
        return enrichment.run_batch_enrichment(db, payload)
    except service.DomainError as exc:
        _raise_http(exc)


@router.get("/enrichment/batches", response_model=list[BatchEnrichmentSummary])
def list_enrichment_batches_endpoint(
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[BatchEnrichmentSummary]:
    """List persisted batch enrichment runs newest-first."""
    return enrichment.list_enrichment_batches(db, limit=limit)


@router.get("/enrichment/batches/{batch_id}", response_model=BatchEnrichmentReport)
def get_enrichment_batch_endpoint(
    batch_id: UUID,
    db: DbSession,
) -> BatchEnrichmentReport:
    """Retrieve a persisted batch enrichment report by ID."""
    try:
        return enrichment.get_enrichment_batch(db, batch_id)
    except service.DomainError as exc:
        _raise_http(exc)


@router.post(
    "/ingest",
    response_model=SecurityMasterIngestionReport,
    status_code=status.HTTP_201_CREATED,
)
def ingest_security_master_endpoint(
    payload: SecurityMasterIngestRequest,
    db: DbSession,
) -> SecurityMasterIngestionReport:
    """Ingest a permitted NSE or BSE security-master CSV idempotently with provenance."""
    try:
        return ingestion.ingest_security_master(db, payload)
    except service.DomainError as exc:
        _raise_http(exc)


@router.post("/companies", response_model=CompanyRead, status_code=status.HTTP_201_CREATED)
def create_company(payload: CompanyCreate, db: DbSession) -> CompanyRead:
    """Register a corporate issuer."""
    try:
        company = service.create_company(db, payload)
    except service.DomainError as exc:
        _raise_http(exc)
    return CompanyRead.model_validate(company)


@router.get(
    "/classification-review-queue",
    response_model=ClassificationReviewQueueResponse,
)
def get_classification_review_queue_endpoint(
    db: DbSession,
    q: Annotated[str | None, Query(max_length=120)] = None,
    filter: Annotated[ClassificationQueueFilter, Query()] = "needs_attention",
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ClassificationReviewQueueResponse:
    """Return a searchable, paginated queue of companies requiring classification review."""
    return classification.list_classification_review_queue(
        db, q=q, queue_filter=filter, limit=limit, offset=offset
    )


@router.get(
    "/companies/{company_id}/classification",
    response_model=CompanyClassificationRead,
)
def get_company_classification_endpoint(
    company_id: UUID,
    db: DbSession,
) -> CompanyClassificationRead:
    """Return company classification, provenance, and template onboarding status."""
    try:
        return classification.get_company_classification(db, company_id)
    except service.DomainError as exc:
        _raise_http(exc)


@router.get(
    "/companies/{company_id}/research-profile",
    response_model=CompanyResearchProfileRead,
)
def get_company_research_profile_endpoint(
    company_id: UUID,
    db: DbSession,
    security_id: Annotated[UUID | None, Query()] = None,
    as_of_date: Annotated[date | None, Query()] = None,
    reporting_basis: Annotated[Literal["standalone", "consolidated"] | None, Query()] = None,
) -> CompanyResearchProfileRead:
    """Return unified company classification, data coverage, and report-readiness profile."""
    try:
        return enrichment.get_company_research_profile(
            db,
            company_id,
            security_id=security_id,
            as_of_date=as_of_date,
            reporting_basis=reporting_basis,
        )
    except service.DomainError as exc:
        _raise_http(exc)


@router.post(
    "/companies/{company_id}/classification",
    response_model=CompanyClassificationRead,
    status_code=status.HTTP_201_CREATED,
)
def upsert_company_classification_endpoint(
    company_id: UUID,
    payload: CompanyClassificationUpsertRequest,
    db: DbSession,
) -> CompanyClassificationRead:
    """Enrich or update a company's sector/industry classification with provenance."""
    try:
        return classification.upsert_company_classification(db, company_id, payload)
    except service.DomainError as exc:
        _raise_http(exc)


@router.post(
    "/companies/{company_id}/classification/review",
    response_model=CompanyClassificationRead,
)
def review_company_classification_endpoint(
    company_id: UUID,
    payload: CompanyClassificationReviewRequest,
    db: DbSession,
) -> CompanyClassificationRead:
    """Approve or reject a proposed company classification."""
    try:
        return classification.review_company_classification(db, company_id, payload)
    except service.DomainError as exc:
        _raise_http(exc)


@router.post("", response_model=SecurityRead, status_code=status.HTTP_201_CREATED)
def create_security(payload: SecurityCreate, db: DbSession) -> SecurityRead:
    """Register an NSE or BSE listed security for an existing company."""
    try:
        security = service.create_security(db, payload)
    except service.DomainError as exc:
        _raise_http(exc)
    return SecurityRead.model_validate(security)


@router.get("/{security_id}", response_model=SecurityDetailRead)
def get_security(security_id: UUID, db: DbSession) -> SecurityDetailRead:
    """Return security metadata, issuer details, and symbol change history."""
    try:
        security = service.get_security_detail(db, security_id)
    except service.DomainError as exc:
        _raise_http(exc)
    return SecurityDetailRead.model_validate(security)


@router.post("/{security_id}/symbol-changes", response_model=SecurityDetailRead)
def add_symbol_change(
    security_id: UUID,
    payload: SymbolChangeCreate,
    db: DbSession,
) -> SecurityDetailRead:
    """Record a symbol change and update the security's current trading symbol."""
    try:
        security = service.record_symbol_change(db, security_id, payload)
    except service.DomainError as exc:
        _raise_http(exc)
    return SecurityDetailRead.model_validate(security)
