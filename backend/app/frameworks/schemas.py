"""Pydantic schemas for T17 investor-principle assessment frameworks."""

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.financials.schemas import ReportingBasis

FrameworkId = Literal[
    "buffett_inspired",
    "graham_inspired",
    "lynch_inspired",
    "dimon_inspired_risk",
]
CriterionStatus = Literal["pass", "concern", "fail", "insufficient"]


class CriterionDefinitionRead(BaseModel):
    """Public metadata for a single framework criterion."""

    criterion_id: str
    framework_id: FrameworkId
    name: str
    definition: str
    evaluation_logic: str
    required_evidence: list[str]
    metric_ids: list[str]
    applicable_templates: list[str]
    status_interpretation: str
    limitations: list[str]


class FrameworkDefinitionRead(BaseModel):
    """Public metadata for a principle-inspired assessment framework."""

    framework_id: FrameworkId
    name: str
    disclaimer: str
    description: str
    catalogue_version: str
    revision: str
    criteria: list[CriterionDefinitionRead]


class FrameworkAssessmentRequest(BaseModel):
    """Request payload to evaluate principle-inspired checklists for a company."""

    assessment_date: date
    framework_ids: list[FrameworkId] | None = None
    security_id: UUID | None = None
    financial_period_id: UUID | None = None
    reporting_basis: ReportingBasis | None = None
    created_by: str = Field(default="system", min_length=1, max_length=120)


class FrameworkCriterionResultRead(BaseModel):
    """Serialized criterion-level evaluation result."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    assessment_run_id: UUID
    company_id: UUID
    framework_id: FrameworkId
    criterion_id: str
    criterion_name: str
    status: CriterionStatus
    explanation: str
    evidence_json: list[dict[str, Any]]
    metric_values_json: dict[str, Any]
    period_end: date | None
    unit: str | None
    validation_refs_json: dict[str, Any]
    provenance_refs_json: dict[str, Any]
    missing_evidence_json: list[str]
    catalogue_revision: str
    evaluated_at: datetime


class FrameworkAssessmentRunRead(BaseModel):
    """Serialized append-only framework assessment run summary."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    financial_period_id: UUID | None
    template_assignment_id: UUID | None
    template_id: str
    template_revision: str
    assessment_date: date
    catalogue_version: str
    catalogue_revision: str
    catalogue_snapshot_json: dict[str, Any]
    not_applicable_criteria_json: list[dict[str, Any]]
    summary_json: dict[str, Any]
    limitations_json: list[str]
    created_by: str
    evaluated_at: datetime


class FrameworkAssessmentRunDetailRead(FrameworkAssessmentRunRead):
    """Framework assessment run including all criterion-level results."""

    results: list[FrameworkCriterionResultRead]
