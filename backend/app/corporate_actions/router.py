"""API routes for corporate actions and adjusted-price derivation."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.corporate_actions import service
from app.corporate_actions.schemas import (
    AdjustSeriesRequest,
    AdjustSeriesResponse,
    CorporateActionCreate,
    CorporateActionRead,
)
from app.db import get_db
from app.securities.service import ConflictError, DomainError, NotFoundError, ValidationDomainError

router = APIRouter(prefix="/api/v1/corporate-actions", tags=["corporate-actions"])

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


@router.post("", response_model=CorporateActionRead, status_code=status.HTTP_201_CREATED)
def register_corporate_action(
    payload: CorporateActionCreate,
    db: DbSession,
) -> CorporateActionRead:
    """Register a normalized corporate action with provenance."""
    try:
        action = service.register_corporate_action(db, payload)
    except DomainError as exc:
        _raise_http(exc)
    return CorporateActionRead.model_validate(action)


@router.get("", response_model=list[CorporateActionRead])
def list_corporate_actions(
    db: DbSession,
    security_id: Annotated[UUID, Query()],
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> list[CorporateActionRead]:
    """List corporate actions affecting a security and optional ex-date range."""
    try:
        actions = service.list_corporate_actions(
            db, security_id=security_id, start_date=start_date, end_date=end_date
        )
    except DomainError as exc:
        _raise_http(exc)
    return [CorporateActionRead.model_validate(a) for a in actions]


@router.post("/adjust", response_model=AdjustSeriesResponse)
def adjust_price_series(
    payload: AdjustSeriesRequest,
    db: DbSession,
) -> AdjustSeriesResponse:
    """Compute and store backward-adjusted OHLCV observations from unadjusted data."""
    try:
        return service.apply_corporate_actions(db, payload)
    except DomainError as exc:
        _raise_http(exc)
