"""Pydantic schemas for technical indicator endpoints."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

TechnicalAdjustmentPolicy = Literal["unadjusted", "split_bonus_adjusted"]
IndicatorStatus = Literal["calculated", "insufficient_data", "not_calculable"]


class IndicatorSpec(BaseModel):
    """Requested indicator ID and parameter dictionary."""

    indicator_id: str = Field(min_length=1, max_length=40)
    parameters: dict[str, Any] = Field(default_factory=dict)


class TechnicalCalculateRequest(BaseModel):
    """Request to compute technical indicators for a security over a date range or full history."""

    start_date: date | None = None
    end_date: date | None = None
    adjustment_policy: TechnicalAdjustmentPolicy = "unadjusted"
    data_source_id: UUID | None = None
    indicators: list[IndicatorSpec] | None = None

    @model_validator(mode="after")
    def validate_dates(self) -> "TechnicalCalculateRequest":
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date cannot precede start_date")
        return self


class TechnicalIndicatorResultRead(BaseModel):
    """Serialized technical indicator result."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    security_id: UUID
    data_source_id: UUID
    trading_date: date
    indicator_id: str
    parameter_key: str
    parameters_json: dict[str, Any]
    adjustment_policy: TechnicalAdjustmentPolicy
    value: Decimal | None
    components_json: dict[str, Any] | None
    status: IndicatorStatus
    unit: str
    input_start_date: date
    input_end_date: date
    observation_count: int
    retrieval_refs_json: dict[str, Any]
    catalogue_version: str
    explanation: str | None
    calculated_at: datetime


class IndicatorDefinitionRead(BaseModel):
    """Public metadata for an indicator in the catalogue."""

    indicator_id: str
    category: str
    required_inputs: list[str]
    default_parameter_sets: list[dict[str, Any]]
    unit: str
    formula: str
    warmup_description: str
