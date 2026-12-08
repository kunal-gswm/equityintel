"""Pydantic schemas for valuation calculation requests and immutable run outputs."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.financials.schemas import ReportingBasis

Stage1MethodId = Literal["pe", "pb", "fcff_dcf", "residual_income"]
DiscountingConvention = Literal["end_of_year", "mid_year"]
ValuationStatus = Literal[
    "calculated",
    "insufficient_data",
    "blocked_by_quality",
    "not_calculable",
    "unsuitable",
]


class ValuationMethodInfoRead(BaseModel):
    """Public metadata for a valuation method in the catalogue."""

    method_id: str
    name: str
    stage: str
    formula_version: str
    formula_summary: str
    notes: str | None = None


class ValuationCalculateRequest(BaseModel):
    """Explicit valuation calculation request (no silent assumption defaults)."""

    method_id: Stage1MethodId
    valuation_date: date
    security_id: UUID | None = None
    financial_period_id: UUID | None = None
    reporting_basis: ReportingBasis | None = None
    assumptions: dict[str, Any] = Field(default_factory=dict)
    created_by: str = Field(default="system", min_length=1, max_length=120)


class ValuationRunRead(BaseModel):
    """Serialized append-only valuation run with snapshots and quality/suitability metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    security_id: UUID | None
    financial_period_id: UUID | None
    template_assignment_id: UUID | None
    template_id: str
    template_revision: str
    suitability_tier: str
    method_id: str
    formula_version: str
    valuation_date: date
    price_date: date | None
    period_end: date | None
    published_at: datetime | None
    adjustment_policy: str | None
    currency: str
    status: ValuationStatus
    enterprise_value: Decimal | None
    equity_value: Decimal | None
    intrinsic_value_per_share: Decimal | None
    multiple_value: Decimal | None
    reported_inputs_json: dict[str, Any]
    derived_metrics_json: dict[str, Any]
    assumptions_json: dict[str, Any]
    assumption_hash: str
    outputs_json: dict[str, Any]
    sensitivity_json: list[dict[str, Any]] | None
    missing_inputs_json: list[str]
    warnings_json: list[str]
    limitations_json: list[str]
    validation_refs_json: dict[str, Any]
    explanation: str | None
    created_by: str
    calculated_at: datetime
