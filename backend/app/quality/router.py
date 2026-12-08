"""API routes for financial data quality validation and summaries."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.quality import service
from app.quality.schemas import ValidationResultRead, ValidationSummaryRead
from app.securities.service import DomainError, NotFoundError

router = APIRouter(prefix="/api/v1/quality", tags=["quality"])

DbSession = Annotated[Session, Depends(get_db)]


def _raise_http(exc: DomainError) -> None:
    if isinstance(exc, NotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post(
    "/financial-periods/{period_id}/validate",
    response_model=list[ValidationResultRead],
)
def validate_period(period_id: UUID, db: DbSession) -> list[ValidationResultRead]:
    """Run deterministic data quality validation for one financial reporting period."""
    try:
        results = service.validate_financial_period(db, period_id)
    except DomainError as exc:
        _raise_http(exc)
    return [ValidationResultRead.model_validate(r) for r in results]


@router.post(
    "/companies/{company_id}/validate",
    response_model=ValidationSummaryRead,
)
def validate_company(company_id: UUID, db: DbSession) -> ValidationSummaryRead:
    """Run validation across all financial periods of a company plus cross-period checks."""
    try:
        return service.validate_company_financials(db, company_id)
    except DomainError as exc:
        _raise_http(exc)


@router.get(
    "/financial-periods/{period_id}/results",
    response_model=list[ValidationResultRead],
)
def get_period_results(
    period_id: UUID,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ValidationResultRead]:
    """Retrieve validation results for a financial reporting period."""
    try:
        results = service.get_period_validation_results(db, period_id, limit=limit, offset=offset)
    except DomainError as exc:
        _raise_http(exc)
    return [ValidationResultRead.model_validate(r) for r in results]


@router.get(
    "/companies/{company_id}/summary",
    response_model=ValidationSummaryRead,
)
def get_company_summary(
    company_id: UUID,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ValidationSummaryRead:
    """Retrieve company-level financial data quality summary and paginated results."""
    try:
        return service.get_company_quality_summary(db, company_id, limit=limit, offset=offset)
    except DomainError as exc:
        _raise_http(exc)
