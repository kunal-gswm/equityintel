"""Pydantic schemas for fundamental ratio endpoints."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.financials.schemas import ReportingBasis, ReportingFrequency

RatioStatus = Literal["calculated", "insufficient_data", "not_calculable", "blocked_by_quality"]
CalculationMethod = Literal["flow", "point_in_time", "average_balance"]


class RatioResultRead(BaseModel):
    """Serialized fundamental ratio result."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    financial_period_id: UUID
    ratio_id: str
    category: str
    ratio_value: Decimal | None
    status: RatioStatus
    calculation_method: CalculationMethod
    period_frequency: ReportingFrequency
    reporting_basis: ReportingBasis
    currency: str
    unit: str
    inputs_json: dict[str, Any]
    validation_refs_json: dict[str, Any]
    catalogue_version: str
    explanation: str | None
    calculated_at: datetime


class RatioHistoryEntry(BaseModel):
    """Ratio result joined with reporting period dates."""

    period_start: date
    period_end: date
    fiscal_year: str
    ratio: RatioResultRead


class RatioDefinitionRead(BaseModel):
    """Public metadata for a ratio in the catalogue."""

    ratio_id: str
    category: str
    formula: str
    required_metrics: list[tuple[str, str]]
    unit: str
    uses_average_balance: bool
    blocking_rules: list[str]
    interpretation: str
