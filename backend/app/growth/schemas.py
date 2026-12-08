"""Pydantic schemas for financial growth and trend analytics endpoints."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.financials.schemas import ReportingBasis

GrowthType = Literal["qoq", "yoy", "hoh", "annual_yoy"]
GrowthStatus = Literal[
    "calculated",
    "insufficient_data",
    "not_calculable",
    "not_meaningful",
    "blocked_by_quality",
]


class GrowthResultRead(BaseModel):
    """Serialized historical growth calculation result."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    current_period_id: UUID
    comparison_period_id: UUID | None
    metric_id: str
    growth_type: GrowthType
    reporting_basis: ReportingBasis
    current_value: Decimal | None
    previous_value: Decimal | None
    growth_pct: Decimal | None
    status: GrowthStatus
    currency: str
    unit: str | None
    inputs_json: dict[str, Any]
    validation_refs_json: dict[str, Any]
    catalogue_version: str
    explanation: str | None
    calculated_at: datetime


class GrowthHistoryEntry(BaseModel):
    """Growth result joined with current period dates."""

    period_start: date
    period_end: date
    fiscal_year: str
    growth: GrowthResultRead


class GrowthMetricDefinitionRead(BaseModel):
    """Public metadata for a growth metric in the catalogue."""

    metric_id: str
    formula: str
    required_metrics: list[tuple[str, str]]
    blocking_rules: list[str]
    applicable_frequencies: list[str]
