"""Pydantic schemas for T18 structured non-AI research reports."""

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.financials.schemas import ReportingBasis

ClaimType = Literal[
    "reported_fact",
    "calculated_result",
    "analyst_assumption",
    "interpretation",
]
CoverageStatus = Literal["complete", "partial", "missing", "blocked_by_quality"]


class ResearchReportGenerateRequest(BaseModel):
    """Request payload to generate and persist a deterministic non-AI research report."""

    as_of_date: date
    security_id: UUID | None = None
    financial_period_id: UUID | None = None
    reporting_basis: ReportingBasis | None = None
    analyst_notes: dict[str, str] = Field(default_factory=dict)
    parent_run_id: UUID | None = None
    scenario_label: str | None = Field(default=None, min_length=1, max_length=120)
    created_by: str = Field(default="system", min_length=1, max_length=120)


class ResearchReportSectionRead(BaseModel):
    """Serialized structured section of a persisted non-AI research report."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    report_run_id: UUID
    section_key: str
    section_title: str
    section_order: int
    coverage_status: CoverageStatus
    summary_text: str
    structured_content_json: dict[str, Any]
    claims_json: list[dict[str, Any]]
    missing_data_json: list[str]
    limitations_json: list[str]
    generated_at: datetime


class ResearchReportSummaryRead(BaseModel):
    """Serialized summary of an append-only persisted research report run."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    security_id: UUID | None
    financial_period_id: UUID | None
    template_assignment_id: UUID | None
    template_id: str
    template_revision: str
    as_of_date: date
    reporting_basis: str | None
    report_catalogue_version: str
    report_catalogue_revision: str
    input_snapshot_json: dict[str, Any]
    data_coverage_json: dict[str, Any]
    missing_data_json: list[str]
    limitations_json: list[str]
    methodology_json: dict[str, Any]
    disclaimer: str
    content_checksum: str
    parent_run_id: UUID | None = None
    scenario_label: str | None = None
    reproducibility_hash: str | None = None
    reproducibility_manifest_json: dict[str, Any] | None = None
    created_by: str
    generated_at: datetime


class ResearchReportDetailRead(ResearchReportSummaryRead):
    """Serialized full research report run with ordered structured sections."""

    sections: list[ResearchReportSectionRead]


ReproducibilityStatus = Literal[
    "exact_match",
    "verified_manifest",
    "upstream_changed",
    "calculation_version_changed",
    "assumptions_or_config_changed",
    "output_mismatch_same_inputs",
    "manifest_integrity_failed",
    "content_integrity_failed",
    "calculation_implementation_unavailable",
    "legacy_unverified",
]


class ReproducibilityVerificationResponse(BaseModel):
    """Deterministic verification result for a saved run or run-to-run comparison."""

    report_id: UUID
    compared_report_id: UUID | None = None
    status: ReproducibilityStatus
    manifest_valid: bool
    reproducibility_hash: str | None = None
    compared_reproducibility_hash: str | None = None
    content_checksum: str
    compared_content_checksum: str | None = None
    differences: list[str] = Field(default_factory=list)
    unavailable_calculation_versions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
