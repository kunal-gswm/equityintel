"""Pydantic schemas for financial reporting periods and statement line items."""

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ReportingFrequency = Literal["quarterly", "half_yearly", "annual"]
ReportingBasis = Literal["standalone", "consolidated"]
StatementType = Literal["income_statement", "balance_sheet", "cash_flow"]
UnitType = Literal[
    "units",
    "thousands",
    "lakhs",
    "crores",
    "percentage",
    "per_share",
    "ratio",
    "other",
]

_CURRENCY_PATTERN = re.compile(r"^[A-Z]{3}$")


class FinancialPeriodCreate(BaseModel):
    """Request payload to register a financial reporting period with T06 provenance."""

    company_id: UUID
    period_start: date
    period_end: date
    fiscal_year: str = Field(min_length=1, max_length=16)
    reporting_frequency: ReportingFrequency
    reporting_basis: ReportingBasis
    published_at: datetime | None = None
    currency: str = Field(default="INR", min_length=3, max_length=3)
    filing_reference: str | None = Field(default=None, max_length=512)
    data_source_id: UUID
    retrieval_id: UUID
    normalized_record_id: UUID

    @field_validator("fiscal_year")
    @classmethod
    def strip_fiscal_year(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("fiscal_year must not be blank")
        return cleaned

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not _CURRENCY_PATTERN.match(cleaned):
            raise ValueError("currency must be a 3-letter ISO code")
        return cleaned

    @model_validator(mode="after")
    def validate_period_dates(self) -> "FinancialPeriodCreate":
        if self.period_end < self.period_start:
            raise ValueError("period_end cannot precede period_start")
        return self


class FinancialLineItemCreate(BaseModel):
    """Request payload for a single statement line item."""

    statement_type: StatementType
    metric_key: str = Field(min_length=1, max_length=64)
    original_label: str = Field(min_length=1, max_length=255)
    reported_value: Decimal | None = None
    unit: UnitType
    original_value_text: str | None = Field(default=None, max_length=64)
    original_unit: str | None = Field(default=None, max_length=64)
    data_source_id: UUID | None = None
    retrieval_id: UUID | None = None
    normalized_record_id: UUID | None = None
    notes: str | None = None

    @field_validator("metric_key", "original_label")
    @classmethod
    def strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("value must not be blank")
        return cleaned

    @model_validator(mode="after")
    def validate_provenance_bundle(self) -> "FinancialLineItemCreate":
        prov = (self.data_source_id, self.retrieval_id, self.normalized_record_id)
        if any(p is not None for p in prov) and not all(p is not None for p in prov):
            raise ValueError(
                "data_source_id, retrieval_id, and normalized_record_id must be "
                "all provided or all omitted"
            )
        return self


class FinancialLineItemBatchCreate(BaseModel):
    """Batch of statement line items to attach to a reporting period."""

    items: list[FinancialLineItemCreate] = Field(min_length=1)


class FinancialLineItemRead(BaseModel):
    """Serialized financial statement line item."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    financial_period_id: UUID
    statement_type: StatementType
    metric_key: str
    original_label: str
    reported_value: Decimal | None
    unit: UnitType
    original_value_text: str | None
    original_unit: str | None
    data_source_id: UUID
    retrieval_id: UUID
    normalized_record_id: UUID
    notes: str | None
    created_at: datetime


class FinancialPeriodRead(BaseModel):
    """Serialized financial reporting period."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    period_start: date
    period_end: date
    fiscal_year: str
    reporting_frequency: ReportingFrequency
    reporting_basis: ReportingBasis
    published_at: datetime | None
    has_unknown_publication_time: bool
    currency: str
    filing_reference: str | None
    data_source_id: UUID
    retrieval_id: UUID
    normalized_record_id: UUID
    created_at: datetime
    updated_at: datetime


class FinancialPeriodDetailRead(FinancialPeriodRead):
    """Financial reporting period with all statement line items."""

    line_items: list[FinancialLineItemRead]


class FinancialLineItemQueryEntry(BaseModel):
    """Line item joined with its reporting period metadata for range queries."""

    period_id: UUID
    company_id: UUID
    period_start: date
    period_end: date
    fiscal_year: str
    reporting_frequency: ReportingFrequency
    reporting_basis: ReportingBasis
    published_at: datetime | None
    currency: str
    line_item: FinancialLineItemRead
