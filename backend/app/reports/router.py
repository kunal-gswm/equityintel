"""FastAPI router for T18 structured non-AI research reports and T19 PDF export."""

import logging
import re
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.db import get_db
from app.reports import service
from app.reports.pdf import render_research_report_pdf
from app.reports.schemas import (
    ReproducibilityVerificationResponse,
    ResearchReportDetailRead,
    ResearchReportGenerateRequest,
    ResearchReportSummaryRead,
)
from app.securities.service import NotFoundError, ValidationDomainError
from app.security import SecretRedactingFilter, redact_secrets, sanitize_download_filename

logger = logging.getLogger("equityintel.reports")
if not any(isinstance(f, SecretRedactingFilter) for f in logger.filters):
    logger.addFilter(SecretRedactingFilter())

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])
DbSession = Annotated[Session, Depends(get_db)]


@router.post(
    "/companies/{company_id}/generate",
    response_model=ResearchReportDetailRead,
    status_code=status.HTTP_201_CREATED,
)
def generate_company_report(
    company_id: UUID,
    payload: ResearchReportGenerateRequest,
    db: DbSession,
) -> ResearchReportDetailRead:
    """Generate and persist a deterministic non-AI structured research report."""
    try:
        run = service.generate_research_report(db, company_id, payload)
        return ResearchReportDetailRead.model_validate(run)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValidationDomainError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.get("/companies/{company_id}/latest", response_model=ResearchReportDetailRead)
def get_latest_company_report(
    company_id: UUID,
    db: DbSession,
) -> ResearchReportDetailRead:
    """Return the latest persisted structured research report for a company."""
    try:
        run = service.get_latest_research_report(db, company_id)
        return ResearchReportDetailRead.model_validate(run)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/companies/{company_id}/history", response_model=list[ResearchReportSummaryRead])
def list_company_reports(
    company_id: UUID,
    db: DbSession,
) -> list[ResearchReportSummaryRead]:
    """List append-only structured research report history for a company."""
    try:
        runs = service.list_research_reports(db, company_id)
        return [ResearchReportSummaryRead.model_validate(r) for r in runs]
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{report_id}", response_model=ResearchReportDetailRead)
def get_report_by_id(
    report_id: UUID,
    db: DbSession,
) -> ResearchReportDetailRead:
    """Retrieve a persisted structured research report by its ID."""
    try:
        run = service.get_research_report_by_id(db, report_id)
        return ResearchReportDetailRead.model_validate(run)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{report_id}/reproducibility", response_model=ReproducibilityVerificationResponse)
def verify_report_reproducibility_endpoint(
    report_id: UUID,
    db: DbSession,
    compare_to: UUID | None = None,
) -> ReproducibilityVerificationResponse:
    """Verify a report's reproducibility manifest or compare two persisted runs."""
    try:
        result = service.verify_research_report(db, report_id, compare_to_id=compare_to)
        return ReproducibilityVerificationResponse.model_validate(result)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{report_id}/pdf", response_class=Response)
def export_report_pdf(
    report_id: UUID,
    db: DbSession,
) -> Response:
    """Export an existing persisted T18 research report as a deterministic PDF."""
    try:
        run = service.get_research_report_by_id(db, report_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    try:
        pdf_bytes = render_research_report_pdf(run)
    except Exception as exc:  # pragma: no cover - defensive 500 handler
        logger.error("PDF render failed for report %s: %s", report_id, redact_secrets(str(exc)))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to render PDF for the requested report.",
        ) from exc

    cover_sc = next(
        (s.structured_content_json for s in run.sections if s.section_key == "cover"),
        {},
    )
    sec_info = cover_sc.get("security") or {}
    raw_label = str(
        sec_info.get("symbol") or cover_sc.get("company_name") or str(run.company_id)[:8]
    )
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", raw_label).strip("_") or "report"
    filename = sanitize_download_filename(
        f"{slug}_{run.as_of_date.isoformat()}_{str(run.id)[:8]}.pdf",
        fallback="research_report.pdf",
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
