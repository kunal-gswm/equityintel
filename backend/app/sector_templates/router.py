"""API routes for sector templates, assignments, and valuation suitability."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.financials.schemas import ReportingBasis
from app.sector_templates import service
from app.sector_templates.schemas import (
    CompanySuitabilityReportRead,
    SectorTemplateAssignmentRead,
    SectorTemplateAssignRequest,
    SectorTemplateRead,
)
from app.securities.service import DomainError, NotFoundError, ValidationDomainError

router = APIRouter(prefix="/api/v1/sector-templates", tags=["sector-templates"])

DbSession = Annotated[Session, Depends(get_db)]


def _raise_http(exc: DomainError) -> None:
    if isinstance(exc, NotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, ValidationDomainError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("", response_model=list[SectorTemplateRead])
def list_sector_templates() -> list[SectorTemplateRead]:
    """List all supported sector templates."""
    return service.list_templates()


@router.get("/{template_id}", response_model=SectorTemplateRead)
def get_sector_template(template_id: str) -> SectorTemplateRead:
    """Retrieve a single sector template definition."""
    try:
        defn = service.get_template_definition(template_id)
    except DomainError as exc:
        _raise_http(exc)
    return service.serialize_template_definition(defn)


@router.post(
    "/companies/{company_id}/assign",
    response_model=SectorTemplateAssignmentRead,
    status_code=status.HTTP_201_CREATED,
)
def assign_company_template(
    company_id: UUID,
    payload: SectorTemplateAssignRequest,
    db: DbSession,
) -> SectorTemplateAssignmentRead:
    """Assign or reassign a sector template to a company while preserving audit history."""
    try:
        assignment = service.assign_sector_template(db, company_id, payload)
    except DomainError as exc:
        _raise_http(exc)
    return SectorTemplateAssignmentRead.model_validate(assignment)


@router.get(
    "/companies/{company_id}/assignment",
    response_model=SectorTemplateAssignmentRead,
)
def get_company_current_template(
    company_id: UUID,
    db: DbSession,
    as_of_date: Annotated[date | None, Query()] = None,
) -> SectorTemplateAssignmentRead:
    """Retrieve a company's current (or as-of-date) persisted sector-template assignment."""
    try:
        assignment = service.get_current_assignment(db, company_id, as_of_date=as_of_date)
    except DomainError as exc:
        _raise_http(exc)
    if assignment is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Company {company_id} has an unresolved sector-template classification.",
        )
    return SectorTemplateAssignmentRead.model_validate(assignment)


@router.get(
    "/companies/{company_id}/history",
    response_model=list[SectorTemplateAssignmentRead],
)
def get_company_template_history(
    company_id: UUID,
    db: DbSession,
) -> list[SectorTemplateAssignmentRead]:
    """Retrieve full audit history of sector-template assignments for a company."""
    try:
        rows = service.get_assignment_history(db, company_id)
    except DomainError as exc:
        _raise_http(exc)
    return [SectorTemplateAssignmentRead.model_validate(r) for r in rows]


@router.get(
    "/companies/{company_id}/suitability",
    response_model=CompanySuitabilityReportRead,
)
def get_company_suitability(
    company_id: UUID,
    db: DbSession,
    financial_period_id: Annotated[UUID | None, Query()] = None,
    reporting_basis: Annotated[ReportingBasis | None, Query()] = None,
    as_of_date: Annotated[date | None, Query()] = None,
    allow_unresolved: Annotated[bool, Query()] = False,
) -> CompanySuitabilityReportRead:
    """Evaluate metric applicability and valuation suitability for a company."""
    try:
        report = service.evaluate_company_suitability(
            db,
            company_id,
            financial_period_id=financial_period_id,
            reporting_basis=reporting_basis,
            as_of_date=as_of_date,
        )
    except DomainError as exc:
        _raise_http(exc)

    if report.resolution_status == "unresolved" and not allow_unresolved:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=report.unresolved_reason or "Company sector classification is unresolved.",
        )
    return report
