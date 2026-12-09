"""Pydantic schemas for company and security master endpoints."""

import re
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ExchangeCode = Literal["NSE", "BSE"]
SecurityType = Literal["EQUITY", "PREFERENCE", "REIT", "INVIT", "ETF", "OTHER"]
ListingStatus = Literal["ACTIVE", "SUSPENDED", "DELISTED"]
ResolutionStatus = Literal["exact", "ambiguous", "not_found"]

_ISIN_PATTERN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
_BSE_CODE_PATTERN = re.compile(r"^\d{6}$")


class CompanyCreate(BaseModel):
    """Request payload to register an issuer."""

    legal_name: str = Field(min_length=1, max_length=255)
    common_name: str = Field(min_length=1, max_length=255)
    cin: str | None = Field(default=None, max_length=21)
    sector: str | None = Field(default=None, max_length=120)
    industry: str | None = Field(default=None, max_length=120)
    website: str | None = Field(default=None, max_length=512)
    allow_duplicate_name: bool = False

    @field_validator("legal_name", "common_name")
    @classmethod
    def strip_required_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("name must not be blank")
        return cleaned

    @field_validator("cin")
    @classmethod
    def normalize_cin(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        return cleaned or None


class CompanyRead(BaseModel):
    """Serialized issuer record."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    legal_name: str
    common_name: str
    cin: str | None
    sector: str | None
    industry: str | None
    website: str | None
    created_at: datetime
    updated_at: datetime


class SecurityCreate(BaseModel):
    """Request payload to register an NSE or BSE listed security."""

    company_id: UUID
    isin: str = Field(min_length=12, max_length=12)
    exchange: ExchangeCode
    symbol: str = Field(min_length=1, max_length=32)
    bse_security_code: str | None = Field(default=None, max_length=16)
    series: str = Field(default="", max_length=16)
    security_type: SecurityType = "EQUITY"
    listing_status: ListingStatus = "ACTIVE"
    listing_date: date | None = None
    delisting_date: date | None = None
    currency: str = Field(default="INR", min_length=3, max_length=3)

    @field_validator("isin")
    @classmethod
    def validate_isin(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not _ISIN_PATTERN.match(cleaned):
            raise ValueError("ISIN must match 12-character ISO 6166 format")
        return cleaned

    @field_validator("symbol", "series", "currency")
    @classmethod
    def normalize_upper(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("symbol")
    @classmethod
    def validate_symbol_non_empty(cls, value: str) -> str:
        if not value:
            raise ValueError("symbol must not be blank")
        return value

    @field_validator("bse_security_code")
    @classmethod
    def normalize_bse_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if not _BSE_CODE_PATTERN.match(cleaned):
            raise ValueError("bse_security_code must be a 6-digit numeric code")
        return cleaned

    @model_validator(mode="after")
    def validate_exchange_fields(self) -> "SecurityCreate":
        if self.exchange == "BSE" and not self.bse_security_code:
            raise ValueError("bse_security_code is required for BSE listings")
        if self.exchange == "NSE" and self.bse_security_code is not None:
            raise ValueError("bse_security_code must be omitted for NSE listings")
        if self.listing_date and self.delisting_date and self.delisting_date < self.listing_date:
            raise ValueError("delisting_date cannot precede listing_date")
        return self


class SymbolChangeCreate(BaseModel):
    """Request payload to record a trading symbol change."""

    new_symbol: str = Field(min_length=1, max_length=32)
    effective_date: date
    reason: str | None = Field(default=None, max_length=255)

    @field_validator("new_symbol")
    @classmethod
    def normalize_new_symbol(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise ValueError("new_symbol must not be blank")
        return cleaned


class SymbolHistoryRead(BaseModel):
    """Serialized historical symbol change entry."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    security_id: UUID
    old_symbol: str
    new_symbol: str
    effective_date: date
    reason: str | None
    created_at: datetime


class SecurityRead(BaseModel):
    """Serialized exchange security record."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    isin: str
    exchange: ExchangeCode
    symbol: str
    bse_security_code: str | None
    series: str
    security_type: SecurityType
    listing_status: ListingStatus
    listing_date: date | None
    delisting_date: date | None
    currency: str
    created_at: datetime
    updated_at: datetime


class SecurityDetailRead(SecurityRead):
    """Security record with linked company and symbol change history."""

    company: CompanyRead
    symbol_history: list[SymbolHistoryRead]


class SecuritySearchMatch(BaseModel):
    """Single candidate returned by security search."""

    security_id: UUID
    company_id: UUID
    company_common_name: str
    company_legal_name: str
    exchange: ExchangeCode
    symbol: str
    bse_security_code: str | None
    isin: str
    series: str
    security_type: SecurityType
    listing_status: ListingStatus
    match_reason: str


class SecuritySearchResponse(BaseModel):
    """Search response exposing unambiguous or ambiguous matches."""

    query: str
    resolution_status: ResolutionStatus
    matches: list[SecuritySearchMatch]


class SecurityMasterIngestRequest(BaseModel):
    """Request payload to ingest a permitted NSE or BSE security-master reference CSV."""

    data_source_id: UUID | None = None
    exchange: ExchangeCode = "NSE"
    csv_content: str | None = Field(default=None, min_length=1)
    source_url: str | None = Field(default=None, max_length=512)
    source_reference: str | None = Field(default=None, max_length=512)
    as_of_date: date | None = None
    fail_on_invalid: bool = False

    @model_validator(mode="after")
    def validate_payload_source(self) -> "SecurityMasterIngestRequest":
        if not self.csv_content and not self.source_url:
            raise ValueError("either csv_content or source_url must be provided")
        if self.csv_content and self.source_url:
            raise ValueError("provide either csv_content or source_url, not both")
        return self


class SecurityMasterIngestionError(BaseModel):
    """Row-level validation or conflict error recorded during security-master ingestion."""

    row_number: int
    symbol: str | None = None
    isin: str | None = None
    reason: str


class SecurityMasterIngestionReport(BaseModel):
    """Summary report of an idempotent security-master ingestion run."""

    data_source_id: UUID
    retrieval_id: UUID
    raw_payload_id: UUID | None = None
    payload_checksum: str
    exchange: ExchangeCode
    total_rows: int
    valid_rows: int
    invalid_rows: int
    created_companies: int
    created_securities: int
    updated_securities: int
    unchanged_securities: int
    symbol_changes_recorded: int
    errors: list[SecurityMasterIngestionError] = Field(default_factory=list)


class SecurityMasterCoverageRead(BaseModel):
    """Aggregate coverage summary of the persisted security master."""

    total_companies: int
    total_securities: int
    nse_securities: int
    bse_securities: int
    distinct_isins: int
    active_securities: int
    suspended_securities: int
    delisted_securities: int
    by_security_type: dict[str, int]


ClassificationStatus = Literal[
    "pending",
    "awaiting_review",
    "verified",
    "ambiguous",
    "unsupported",
]
ClassificationReviewStatus = Literal[
    "not_required",
    "pending_review",
    "analyst_reviewed",
    "rejected",
]
ClassificationSourceKind = Literal[
    "external_filing",
    "exchange_disclosure",
    "analyst_reviewed",
    "legacy_company_record",
]
OnboardingState = Literal[
    "classification_pending",
    "classification_awaiting_review",
    "template_assignment_pending",
    "research_ready",
    "unsupported_classification",
]
AssignmentStatus = Literal[
    "assigned",
    "exact_classification_match",
    "unassigned",
    "unresolved",
]


class CompanyClassificationUpsertRequest(BaseModel):
    """Request to enrich or update a company's sector/industry classification."""

    sector: str | None = Field(default=None, max_length=120)
    industry: str | None = Field(default=None, max_length=120)
    classification_source: Literal[
        "external_filing",
        "exchange_disclosure",
        "analyst_reviewed",
    ] = "analyst_reviewed"
    source_reference: str | None = Field(default=None, max_length=512)
    raw_reported_text: str | None = Field(default=None, max_length=8000)
    data_source_id: UUID | None = None
    effective_date: date | None = None
    require_review: bool = False
    auto_assign_template: bool = False
    assigned_by: str = Field(default="analyst", min_length=1, max_length=120)
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("sector", "industry", "source_reference", "notes")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.strip().split())
        return cleaned or None

    @model_validator(mode="after")
    def validate_classification_inputs(self) -> "CompanyClassificationUpsertRequest":
        if not self.sector and not self.industry:
            raise ValueError("at least one of sector or industry must be provided")
        if (
            self.classification_source in {"external_filing", "exchange_disclosure"}
            and not self.source_reference
        ):
            raise ValueError(
                "source_reference is required for external_filing or exchange_disclosure"
            )
        return self


class CompanyClassificationReviewRequest(BaseModel):
    """Request to approve or reject a proposed company classification."""

    decision: Literal["approve", "reject"]
    sector: str | None = Field(default=None, max_length=120)
    industry: str | None = Field(default=None, max_length=120)
    effective_date: date | None = None
    reviewed_by: str = Field(default="analyst", min_length=1, max_length=120)
    review_notes: str | None = Field(default=None, max_length=1000)
    assign_template: bool = True

    @field_validator("sector", "industry", "review_notes")
    @classmethod
    def strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.strip().split())
        return cleaned or None


class CompanyClassificationRead(BaseModel):
    """Serialized company classification, provenance, and template onboarding status."""

    company_id: UUID
    legal_name: str
    common_name: str
    sector: str | None
    industry: str | None
    classification_status: ClassificationStatus
    review_status: ClassificationReviewStatus
    classification_source: ClassificationSourceKind | None
    effective_date: date | None
    source_reference: str | None
    data_source_id: UUID | None
    retrieval_id: UUID | None
    raw_payload_id: UUID | None
    normalized_record_id: UUID | None
    retrieved_at: datetime | None
    reviewed_by: str | None
    review_notes: str | None
    applicable_template_id: str | None
    applicable_template_name: str | None
    assignment_status: AssignmentStatus
    active_assignment_id: UUID | None
    active_assignment_source: str | None
    active_assignment_effective_date: date | None
    onboarding_state: OnboardingState
    blocking_reason: str | None
