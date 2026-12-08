"""API routes for fundamental financial ratios."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.financials.schemas import ReportingBasis
from app.ratios import service
from app.ratios.catalogue import RATIO_CATALOGUE
from app.ratios.schemas import RatioDefinitionRead, RatioHistoryEntry, RatioResultRead
from app.securities.service import DomainError, NotFoundError, ValidationDomainError

router = APIRouter(prefix="/api/v1/ratios", tags=["ratios"])

DbSession = Annotated[Session, Depends(get_db)]


def _raise_http(exc: DomainError) -> None:
    if isinstance(exc, NotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, ValidationDomainError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/catalogue", response_model=list[RatioDefinitionRead])
def get_ratio_catalogue() -> list[RatioDefinitionRead]:
    """Return the documented fundamental ratio catalogue."""
    return [
        RatioDefinitionRead(
            ratio_id=d.ratio_id,
            category=d.category,
            formula=d.formula,
            required_metrics=list(d.required_metrics),
            unit=d.unit,
            uses_average_balance=d.uses_average_balance,
            blocking_rules=list(d.blocking_rules),
            interpretation=d.interpretation,
        )
        for d in RATIO_CATALOGUE
    ]


@router.post(
    "/financial-periods/{period_id}/calculate",
    response_model=list[RatioResultRead],
)
def calculate_period_ratios(period_id: UUID, db: DbSession) -> list[RatioResultRead]:
    """Calculate all fundamental ratios for a single financial reporting period."""
    try:
        results = service.calculate_ratios_for_period(db, period_id)
    except DomainError as exc:
        _raise_http(exc)
    return [RatioResultRead.model_validate(r) for r in results]


@router.post(
    "/companies/{company_id}/calculate",
    response_model=list[RatioResultRead],
)
def calculate_company_ratios(company_id: UUID, db: DbSession) -> list[RatioResultRead]:
    """Calculate fundamental ratios for all financial periods of a company."""
    try:
        results = service.calculate_ratios_for_company(db, company_id)
    except DomainError as exc:
        _raise_http(exc)
    return [RatioResultRead.model_validate(r) for r in results]


@router.get(
    "/financial-periods/{period_id}",
    response_model=list[RatioResultRead],
)
def get_period_ratios(
    period_id: UUID,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[RatioResultRead]:
    """Retrieve stored ratio results for a financial reporting period."""
    try:
        results = service.get_period_ratios(db, period_id, limit=limit, offset=offset)
    except DomainError as exc:
        _raise_http(exc)
    return [RatioResultRead.model_validate(r) for r in results]


@router.get("/companies/{company_id}/history", response_model=list[RatioHistoryEntry])
def query_company_ratios(
    company_id: UUID,
    db: DbSession,
    ratio_id: Annotated[str | None, Query()] = None,
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
    reporting_basis: Annotated[ReportingBasis | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[RatioHistoryEntry]:
    """Query a company's ratio history by ratio ID, date range, and reporting basis."""
    try:
        return service.query_company_ratio_history(
            db,
            company_id=company_id,
            ratio_id=ratio_id,
            start_date=start_date,
            end_date=end_date,
            reporting_basis=reporting_basis,
            limit=limit,
            offset=offset,
        )
    except DomainError as exc:
        _raise_http(exc)
