"""FastAPI router for T18 structured non-AI research reports."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.reports import service
from app.reports.schemas import (
    ResearchReportDetailRead,
    ResearchReportGenerateRequest,
    ResearchReportSummaryRead,
)
from app.securities.service import NotFoundError, ValidationDomainError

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
