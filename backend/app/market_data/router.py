"""API routes for historical daily OHLCV ingestion and queries."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.market_data import service
from app.market_data.schemas import (
    AdjustmentPolicy,
    IngestionStatusItem,
    MarketDataIngestRequest,
    MarketDataIngestResponse,
    MarketOhlcvQueryResponse,
)
from app.securities.service import ConflictError, DomainError, NotFoundError, ValidationDomainError

router = APIRouter(prefix="/api/v1/market-data", tags=["market-data"])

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
    if isinstance(exc, service.UpstreamProviderError):
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post(
    "/ingest",
    response_model=MarketDataIngestResponse,
    status_code=status.HTTP_201_CREATED,
)
def ingest_market_data(
    payload: MarketDataIngestRequest,
    db: DbSession,
) -> MarketDataIngestResponse:
    """Ingest daily unadjusted OHLCV bars for an NSE security."""
    try:
        return service.ingest_daily_ohlcv(db, payload)
    except DomainError as exc:
        _raise_http(exc)


@router.get("/ohlcv", response_model=MarketOhlcvQueryResponse)
def query_ohlcv(
    db: DbSession,
    security_id: Annotated[UUID, Query()],
    start_date: Annotated[date, Query()],
    end_date: Annotated[date, Query()],
    adjustment_policy: Annotated[AdjustmentPolicy, Query()] = "unadjusted",
    data_source_id: Annotated[UUID | None, Query()] = None,
) -> MarketOhlcvQueryResponse:
    """Query daily OHLCV bars for a security and date range."""
    try:
        return service.query_ohlcv(
            db,
            security_id,
            start_date,
            end_date,
            adjustment_policy=adjustment_policy,
            data_source_id=data_source_id,
        )
    except DomainError as exc:
        _raise_http(exc)


@router.get("/ingestion-status", response_model=list[IngestionStatusItem])
def get_ingestion_status(
    db: DbSession,
    security_id: Annotated[UUID | None, Query()] = None,
    data_source_id: Annotated[UUID | None, Query()] = None,
) -> list[IngestionStatusItem]:
    """Inspect market-data ingestion retrievals, failures, and staleness."""
    return service.list_ingestion_status(
        db, security_id=security_id, data_source_id=data_source_id
    )
