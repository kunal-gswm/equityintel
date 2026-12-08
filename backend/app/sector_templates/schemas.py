"""Pydantic schemas for sector templates and valuation suitability endpoints."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

SuitabilityTier = Literal["primary", "eligible", "secondary", "limited", "unsuitable"]
MetricApplicabilityTier = Literal["required", "optional", "inapplicable"]
MetricAvailabilityStatus = Literal[
    "available", "unavailable", "blocked_by_quality", "inapplicable"
]
ValuationReadinessStatus = Literal[
    "data_available", "insufficient_data", "blocked_by_quality", "unsuitable"
]
AssignmentSource = Literal["manual", "exact_classification", "system"]


class ValuationMethodRead(BaseModel):
    """Public metadata for a valuation method under a sector template."""

    method_id: str
    name: str
    suitability: SuitabilityTier
    rationale: str
    required_metrics: list[str]
    limitations: list[str]


class TemplateChangeEntryRead(BaseModel):
    """Recorded revision history entry for a sector template."""

    revision: str
    effective_date: date
    summary: str


class SectorTemplateRead(BaseModel):
    """Complete public definition of a sector template."""

    template_id: str
    name: str
    description: str
    definition_version: str
    revision: str
    effective_date: date
    applicable_classifications: list[str]
    applicable_metrics: list[str]
    required_metrics: list[str]
    optional_metrics: list[str]
    inapplicable_metrics: list[str]
    supported_valuation_methods: list[ValuationMethodRead]
    restricted_valuation_methods: list[ValuationMethodRead]
    required_input_data: list[str]
    known_limitations: list[str]
    change_history: list[TemplateChangeEntryRead]


class SectorTemplateAssignRequest(BaseModel):
    """Request payload to assign or reassign a sector template to a company."""

    template_id: str = Field(min_length=1, max_length=64)
    assignment_reason: str = Field(min_length=3, max_length=1000)
    effective_date: date
    assigned_by: str = Field(default="system", min_length=1, max_length=120)
    assignment_source: AssignmentSource = "manual"


class SectorTemplateAssignmentRead(BaseModel):
    """Serialized persisted sector-template assignment record."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    template_id: str
    previous_template_id: str | None
    template_definition_version: str
    template_revision: str
    template_snapshot_json: dict[str, Any]
    assignment_reason: str
    effective_date: date
    assigned_by: str
    assignment_source: AssignmentSource
    is_current: bool
    changed_at: datetime


class MetricApplicabilityRead(BaseModel):
    """Deterministic applicability and availability evaluation for a single metric."""

    metric_id: str
    label: str
    applicability: MetricApplicabilityTier
    availability_status: MetricAvailabilityStatus
    source_kind: str
    required_inputs: list[str] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    value: Decimal | None = None
    unit: str | None = None
    blocking_rule_ids: list[str]
    notes: str | None = None


class ValuationSuitabilityRead(BaseModel):
    """Valuation method suitability paired with separate T10/data readiness evaluation."""

    method_id: str
    name: str
    suitability: SuitabilityTier
    readiness_status: ValuationReadinessStatus
    rationale: str
    limitations: list[str]
    required_metrics: list[str]
    missing_required_metrics: list[str]
    blocked_required_metrics: list[str]


class CompanySuitabilityReportRead(BaseModel):
    """Full metric-applicability and valuation-suitability report for a company."""

    company_id: UUID
    company_sector: str | None = None
    company_industry: str | None = None
    as_of_date: date | None = None
    resolution_status: Literal["resolved", "unresolved"]
    resolution_source: Literal["persisted_assignment", "exact_classification", "unresolved"]
    template_id: str | None = None
    template_name: str | None = None
    template_definition_version: str | None = None
    template_revision: str | None = None
    unresolved_reason: str | None = None
    financial_period_id: UUID | None = None
    period_end: date | None = None
    reporting_basis: str | None = None
    quality_warnings: list[str] = Field(default_factory=list)
    quality_failures: list[str] = Field(default_factory=list)
    applicable_metrics: list[MetricApplicabilityRead] = Field(default_factory=list)
    required_metrics: list[MetricApplicabilityRead] = Field(default_factory=list)
    optional_metrics: list[MetricApplicabilityRead] = Field(default_factory=list)
    inapplicable_metrics: list[MetricApplicabilityRead] = Field(default_factory=list)
    missing_required_inputs: list[str] = Field(default_factory=list)
    blocked_metrics: list[str] = Field(default_factory=list)
    supported_valuation_methods: list[ValuationSuitabilityRead] = Field(default_factory=list)
    restricted_valuation_methods: list[ValuationSuitabilityRead] = Field(default_factory=list)
    unsuitable_valuation_methods: list[ValuationSuitabilityRead] = Field(default_factory=list)
