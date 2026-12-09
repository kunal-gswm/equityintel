"""Pydantic schemas for T16 risk assessment requests and persistent risk register."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.financials.schemas import ReportingBasis

RiskCategory = Literal[
    "financial",
    "business",
    "market",
    "governance",
    "liquidity",
    "credit",
    "macro",
]
AssessmentStatus = Literal[
    "assessed",
    "missing_evidence",
    "not_applicable",
    "unable_to_assess",
]
RiskLevel = Literal["low", "medium", "high", "unknown"]
StressType = Literal[
    "revenue_decline",
    "operating_margin_compression",
    "higher_borrowing_costs",
    "increased_credit_losses",
    "reduced_liquidity",
]


class AnalystRiskAttestation(BaseModel):
    """Explicit analyst-supplied governance or macro risk finding with source reference."""

    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str = Field(min_length=3, max_length=2000)
    likelihood: Literal["low", "medium", "high"]
    impact: Literal["low", "medium", "high"]
    source_reference: str = Field(min_length=2, max_length=500)


class StressAssumptionInput(BaseModel):
    """Explicit, user-supplied stress assumption (no default stress percentages)."""

    stress_type: StressType
    shock_value: Decimal
    rationale: str = Field(min_length=3, max_length=500)


class RiskAssessmentRequest(BaseModel):
    """Request payload to execute an auditable company risk assessment."""

    assessment_date: date
    security_id: UUID | None = None
    financial_period_id: UUID | None = None
    reporting_basis: ReportingBasis | None = None
    governance_findings: list[AnalystRiskAttestation] = Field(default_factory=list)
    macro_exposures: list[AnalystRiskAttestation] = Field(default_factory=list)
    stress_assumptions: list[StressAssumptionInput] = Field(default_factory=list)
    created_by: str = Field(default="system", min_length=1, max_length=120)


class RiskRegisterEntryRead(BaseModel):
    """Serialized individual risk register entry."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    assessment_run_id: UUID
    company_id: UUID
    rule_id: str
    category: RiskCategory
    title: str
    description: str
    sector_applicability: str
    assessment_status: AssessmentStatus
    likelihood: RiskLevel
    impact: RiskLevel
    evidence_json: list[dict[str, Any]]
    evidence_period_end: date | None
    evidence_price_date: date | None
    provenance_refs_json: dict[str, Any]
    monitoring_indicators_json: list[str]
    trigger_conditions: str
    stress_assumptions_json: list[dict[str, Any]]
    missing_evidence_json: list[str]
    rule_set_id: str
    explanation: str | None
    assessed_at: datetime


class RiskAssessmentRunRead(BaseModel):
    """Serialized append-only risk assessment run summary."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    security_id: UUID | None
    financial_period_id: UUID | None
    template_assignment_id: UUID | None
    template_id: str
    template_revision: str
    assessment_date: date
    rule_set_id: str
    assumptions_json: dict[str, Any]
    assumption_hash: str
    stress_results_json: list[dict[str, Any]]
    validation_refs_json: dict[str, Any]
    summary_json: dict[str, Any]
    limitations_json: list[str]
    created_by: str
    assessed_at: datetime


class RiskAssessmentRunDetailRead(RiskAssessmentRunRead):
    """Risk assessment run including all persisted risk register entries."""

    entries: list[RiskRegisterEntryRead]
