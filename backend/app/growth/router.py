"""API routes for financial growth and trend analytics."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.financials.schemas import ReportingBasis
from app.growth import service
from app.growth.catalogue import GROWTH_CATALOGUE
from app.growth.schemas import (
    GrowthHistoryEntry,
    GrowthMetricDefinitionRead,
    GrowthResultRead,
    GrowthType,
)
from app.securities.service import DomainError, NotFoundError, ValidationDomainError

router = APIRouter(prefix="/api/v1/growth", tags=["growth"])

DbSession = Annotated[Session, Depends(get_db)]


def _raise_http(exc: DomainError) -> None:
    if isinstance(exc, NotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, ValidationDomainError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/catalogue", response_model=list[GrowthMetricDefinitionRead])
def get_growth_catalogue() -> list[GrowthMetricDefinitionRead]:
    """Return the documented growth metric catalogue."""
    return [
        GrowthMetricDefinitionRead(
            metric_id=d.metric_id,
            formula=d.formula,
            required_metrics=list(d.required_metrics),
            blocking_rules=list(d.blocking_rules),
            applicable_frequencies=list(d.applicable_frequencies),
        )
        for d in GROWTH_CATALOGUE
    ]


@router.post(
    "/financial-periods/{period_id}/calculate",
    response_model=list[GrowthResultRead],
)
def calculate_period_growth(period_id: UUID, db: DbSession) -> list[GrowthResultRead]:
    """Calculate growth metrics for one financial reporting period."""
    try:
        results = service.calculate_growth_for_period(db, period_id)
    except DomainError as exc:
        _raise_http(exc)
    return [GrowthResultRead.model_validate(r) for r in results]


@router.post(
    "/companies/{company_id}/calculate",
    response_model=list[GrowthResultRead],
)
def calculate_company_growth(company_id: UUID, db: DbSession) -> list[GrowthResultRead]:
    """Calculate growth metrics across all financial periods of a company."""
    try:
        results = service.calculate_growth_for_company(db, company_id)
    except DomainError as exc:
        _raise_http(exc)
    return [GrowthResultRead.model_validate(r) for r in results]


@router.get(
    "/financial-periods/{period_id}",
    response_model=list[GrowthResultRead],
)
def get_period_growth(
    period_id: UUID,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[GrowthResultRead]:
    """Retrieve stored growth results for a financial reporting period."""
    try:
        results = service.get_period_growth(db, period_id, limit=limit, offset=offset)
    except DomainError as exc:
        _raise_http(exc)
    return [GrowthResultRead.model_validate(r) for r in results]


@router.get("/companies/{company_id}/history", response_model=list[GrowthHistoryEntry])
def query_company_growth(
    company_id: UUID,
    db: DbSession,
    metric_id: Annotated[str | None, Query()] = None,
    growth_type: Annotated[GrowthType | None, Query()] = None,
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
    reporting_basis: Annotated[ReportingBasis | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[GrowthHistoryEntry]:
    """Query a company's growth history by metric, growth type, date range, and basis."""
    try:
        return service.query_company_growth_history(
            db,
            company_id=company_id,
            metric_id=metric_id,
            growth_type=growth_type,
            start_date=start_date,
            end_date=end_date,
            reporting_basis=reporting_basis,
            limit=limit,
            offset=offset,
        )
    except DomainError as exc:
        _raise_http(exc)
