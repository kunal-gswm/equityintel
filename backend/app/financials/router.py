"""API routes for financial reporting periods and statement line items."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.financials import service
from app.financials.schemas import (
    FinancialLineItemBatchCreate,
    FinancialLineItemQueryEntry,
    FinancialLineItemRead,
    FinancialPeriodCreate,
    FinancialPeriodDetailRead,
    FinancialPeriodRead,
    ReportingBasis,
    StatementType,
)
from app.securities.service import ConflictError, DomainError, NotFoundError, ValidationDomainError

router = APIRouter(prefix="/api/v1/financials", tags=["financials"])

DbSession = Annotated[Session, Depends(get_db)]


def _raise_http(exc: DomainError) -> None:
    if isinstance(exc, NotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, ConflictError):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if isinstance(exc, ValidationDomainError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/periods", response_model=FinancialPeriodRead, status_code=status.HTTP_201_CREATED)
def create_financial_period(
    payload: FinancialPeriodCreate,
    db: DbSession,
) -> FinancialPeriodRead:
    """Create a financial reporting period with validated T06 provenance."""
    try:
        period = service.create_financial_period(db, payload)
    except DomainError as exc:
        _raise_http(exc)
    return service.to_period_read(period)


@router.get("/periods", response_model=list[FinancialPeriodRead])
def list_financial_periods(
    db: DbSession,
    company_id: Annotated[UUID, Query()],
) -> list[FinancialPeriodRead]:
    """List financial reporting periods for a company."""
    try:
        periods = service.list_financial_periods(db, company_id)
    except DomainError as exc:
        _raise_http(exc)
    return [service.to_period_read(p) for p in periods]


@router.get("/periods/{period_id}", response_model=FinancialPeriodDetailRead)
def get_financial_period(period_id: UUID, db: DbSession) -> FinancialPeriodDetailRead:
    """Retrieve a reporting period with all statement line items."""
    try:
        return service.get_financial_period_detail(db, period_id)
    except DomainError as exc:
        _raise_http(exc)


@router.post(
    "/periods/{period_id}/line-items",
    response_model=list[FinancialLineItemRead],
    status_code=status.HTTP_201_CREATED,
)
def add_line_items(
    period_id: UUID,
    payload: FinancialLineItemBatchCreate,
    db: DbSession,
) -> list[FinancialLineItemRead]:
    """Add statement line items to a financial reporting period."""
    try:
        items = service.add_line_items(db, period_id, payload)
    except DomainError as exc:
        _raise_http(exc)
    return [FinancialLineItemRead.model_validate(i) for i in items]


@router.get("/line-items", response_model=list[FinancialLineItemQueryEntry])
def query_line_items(
    db: DbSession,
    company_id: Annotated[UUID, Query()],
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
    statement_type: Annotated[StatementType | None, Query()] = None,
    reporting_basis: Annotated[ReportingBasis | None, Query()] = None,
    metric_key: Annotated[str | None, Query()] = None,
) -> list[FinancialLineItemQueryEntry]:
    """Query financial line items by company, date range, statement type, and reporting basis."""
    try:
        return service.query_line_items(
            db,
            company_id=company_id,
            start_date=start_date,
            end_date=end_date,
            statement_type=statement_type,
            reporting_basis=reporting_basis,
            metric_key=metric_key,
        )
    except DomainError as exc:
        _raise_http(exc)
