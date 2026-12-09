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
    created_by: str
    generated_at: datetime


class ResearchReportDetailRead(ResearchReportSummaryRead):
    """Serialized full research report run with ordered structured sections."""

    sections: list[ResearchReportSectionRead]
