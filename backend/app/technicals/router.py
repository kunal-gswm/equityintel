"""API routes for deterministic technical indicators."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.securities.service import DomainError, NotFoundError, ValidationDomainError
from app.technicals import service
from app.technicals.catalogue import INDICATOR_CATALOGUE
from app.technicals.schemas import (
    IndicatorDefinitionRead,
    TechnicalAdjustmentPolicy,
    TechnicalCalculateRequest,
    TechnicalIndicatorResultRead,
)

router = APIRouter(prefix="/api/v1/technicals", tags=["technicals"])

DbSession = Annotated[Session, Depends(get_db)]


def _raise_http(exc: DomainError) -> None:
    if isinstance(exc, NotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, ValidationDomainError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/catalogue", response_model=list[IndicatorDefinitionRead])
def get_indicator_catalogue() -> list[IndicatorDefinitionRead]:
    """Return the documented technical indicator catalogue."""
    return [
        IndicatorDefinitionRead(
            indicator_id=d.indicator_id,
            category=d.category,
            required_inputs=list(d.required_inputs),
            default_parameter_sets=[dict(p) for p in d.default_parameter_sets],
            unit=d.unit,
            formula=d.formula,
            warmup_description=d.warmup_description,
        )
        for d in INDICATOR_CATALOGUE
    ]


@router.post(
    "/securities/{security_id}/calculate",
    response_model=list[TechnicalIndicatorResultRead],
)
def calculate_security_indicators(
    security_id: UUID,
    payload: TechnicalCalculateRequest,
    db: DbSession,
) -> list[TechnicalIndicatorResultRead]:
    """Calculate historical technical indicators for a security."""
    try:
        results = service.calculate_indicators(db, security_id, payload)
    except DomainError as exc:
        _raise_http(exc)
    return [TechnicalIndicatorResultRead.model_validate(r) for r in results]


@router.get(
    "/securities/{security_id}/history",
    response_model=list[TechnicalIndicatorResultRead],
)
def get_indicator_history(
    security_id: UUID,
    db: DbSession,
    indicator_id: Annotated[str, Query(min_length=1, max_length=40)],
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
    parameter_key: Annotated[str | None, Query()] = None,
    adjustment_policy: Annotated[TechnicalAdjustmentPolicy, Query()] = "unadjusted",
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[TechnicalIndicatorResultRead]:
    """Retrieve historical technical indicator results for a security."""
    try:
        results = service.query_indicator_history(
            db,
            security_id=security_id,
            indicator_id=indicator_id,
            start_date=start_date,
            end_date=end_date,
            parameter_key=parameter_key,
            adjustment_policy=adjustment_policy,
            limit=limit,
            offset=offset,
        )
    except DomainError as exc:
        _raise_http(exc)
    return [TechnicalIndicatorResultRead.model_validate(r) for r in results]
