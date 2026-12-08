"""API routes for Stage-1 valuation engine and append-only valuation history."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.securities.service import DomainError, NotFoundError, ValidationDomainError
from app.valuations import service
from app.valuations.schemas import (
    Stage1MethodId,
    ValuationCalculateRequest,
    ValuationMethodInfoRead,
    ValuationRunRead,
    ValuationStatus,
)

router = APIRouter(prefix="/api/v1/valuations", tags=["valuations"])

DbSession = Annotated[Session, Depends(get_db)]


def _raise_http(exc: DomainError) -> None:
    if isinstance(exc, NotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, ValidationDomainError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/methods", response_model=list[ValuationMethodInfoRead])
def get_valuation_methods() -> list[ValuationMethodInfoRead]:
    """List Stage-1 and deferred Stage-2 valuation methods."""
    return service.list_valuation_methods()


@router.post(
    "/companies/{company_id}/calculate",
    response_model=ValuationRunRead,
    status_code=status.HTTP_201_CREATED,
)
def calculate_company_valuation(
    company_id: UUID,
    payload: ValuationCalculateRequest,
    db: DbSession,
) -> ValuationRunRead:
    """Calculate and persist an append-only valuation run."""
    try:
        run = service.calculate_valuation(db, company_id, payload)
    except DomainError as exc:
        _raise_http(exc)
    return ValuationRunRead.model_validate(run)


@router.get("/companies/{company_id}/history", response_model=list[ValuationRunRead])
def get_company_valuation_history(
    company_id: UUID,
    db: DbSession,
    method_id: Annotated[Stage1MethodId | None, Query()] = None,
    status_filter: Annotated[ValuationStatus | None, Query(alias="status")] = None,
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ValuationRunRead]:
    """Retrieve append-only historical valuation runs for a company."""
    runs = service.list_company_valuation_history(
        db,
        company_id,
        method_id=method_id,
        status_filter=status_filter,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
        offset=offset,
    )
    return [ValuationRunRead.model_validate(r) for r in runs]


@router.get("/{valuation_id}", response_model=ValuationRunRead)
def get_valuation_by_id(valuation_id: UUID, db: DbSession) -> ValuationRunRead:
    """Retrieve a single valuation run with full snapshots."""
    try:
        run = service.get_valuation_run(db, valuation_id)
    except DomainError as exc:
        _raise_http(exc)
    return ValuationRunRead.model_validate(run)
