"""Pydantic schemas for historical daily OHLCV ingestion and queries."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.provenance.schemas import FreshnessStatus, RetrievalStatus

AdjustmentPolicy = Literal["unadjusted", "split_bonus_adjusted", "total_return_adjusted"]


class MarketDataIngestRequest(BaseModel):
    """Request to ingest daily OHLCV bars for an NSE security over a date range."""

    security_id: UUID
    data_source_id: UUID
    start_date: date
    end_date: date
    raw_csv: str | None = None
    source_reference: str | None = Field(default=None, max_length=512)
    published_at: datetime | None = None
    retrieved_at: datetime | None = None

    @model_validator(mode="after")
    def validate_date_range(self) -> "MarketDataIngestRequest":
        if self.end_date < self.start_date:
            raise ValueError("end_date cannot precede start_date")
        if self.raw_csv is None and not self.source_reference:
            raise ValueError("either raw_csv or source_reference URL must be provided")
        return self


class MarketDataIngestResponse(BaseModel):
    """Summary of a historical OHLCV ingestion run."""

    retrieval_id: UUID
    raw_payload_id: UUID
    normalized_record_id: UUID
    security_id: UUID
    data_source_id: UUID
    retrieval_status: RetrievalStatus
    freshness_status: FreshnessStatus
    is_stale: bool
    inserted_bars: int
    skipped_existing_bars: int
    duplicate_rows_in_payload: int
    warnings: list[str]


class MarketBarRead(BaseModel):
    """Serialized daily OHLCV bar with units, adjustment policy, and provenance."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    security_id: UUID
    data_source_id: UUID
    retrieval_id: UUID
    normalized_record_id: UUID
    trading_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    currency: str
    price_unit: str
    adjustment_policy: AdjustmentPolicy
    retrieved_at: datetime


class MarketOhlcvQueryResponse(BaseModel):
    """Date-range OHLCV query response with explicit unobserved-weekday visibility."""

    security_id: UUID
    data_source_id: UUID | None
    start_date: date
    end_date: date
    currency: str
    price_unit: str
    adjustment_policy: AdjustmentPolicy
    observed_sessions: int
    holiday_calendar_applied: bool = False
    unobserved_weekdays: list[date]
    bars: list[MarketBarRead]
    warnings: list[str]


class IngestionStatusItem(BaseModel):
    """Ingestion retrieval status entry for a security or data source."""

    retrieval_id: UUID
    data_source_id: UUID
    security_id: UUID | None
    retrieval_status: RetrievalStatus
    freshness_status: FreshnessStatus
    is_stale: bool
    has_unknown_publication_time: bool
    source_reference: str | None
    error_detail: str | None
    retrieved_at: datetime
    published_at: datetime | None
