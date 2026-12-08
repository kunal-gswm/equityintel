"""Pydantic schemas for financial data quality validation and summaries."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

EntityType = Literal["financial_period", "company"]
Severity = Literal["info", "warning", "error"]
ValidationStatus = Literal["passed", "failed", "insufficient_data"]


class ValidationResultRead(BaseModel):
    """Serialized validation check result."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    entity_type: EntityType
    entity_id: UUID
    company_id: UUID
    financial_period_id: UUID | None
    financial_line_item_id: UUID | None
    rule_id: str
    rule_set_id: str
    severity: Severity
    status: ValidationStatus
    explanation: str
    observed_json: dict[str, Any] | None
    expected_json: dict[str, Any] | None
    validated_at: datetime


class ValidationSummaryRead(BaseModel):
    """Aggregated data-quality summary with paginated validation results."""

    company_id: UUID
    rule_set_id: str
    total_checks: int
    passed_count: int
    failed_count: int
    insufficient_data_count: int
    info_count: int
    warning_count: int
    error_count: int
    results: list[ValidationResultRead]
