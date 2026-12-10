"""Pydantic schemas for company and security master endpoints."""

import re
from datetime import date, datetime
from typing import Any, Literal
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
    "batch_import",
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
    source_reference: str | None = Field(default=None, max_length=512)
    data_source_id: UUID | None = None
    assign_template: bool = True

    @field_validator("sector", "industry", "review_notes", "source_reference")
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
    source_provider_name: str | None = None
    source_licensing_status: str | None = None
    data_source_id: UUID | None
    retrieval_id: UUID | None
    raw_payload_id: UUID | None
    normalized_record_id: UUID | None
    retrieved_at: datetime | None
    reviewed_by: str | None
    review_notes: str | None
    raw_reported_text: str | None = None
    submitted_record: dict[str, Any] | None = None
    source_classification_text: str | None = None
    applicable_template_id: str | None
    applicable_template_name: str | None
    assignment_status: AssignmentStatus
    active_assignment_id: UUID | None
    active_assignment_source: str | None
    active_assignment_effective_date: date | None
    onboarding_state: OnboardingState
    blocking_reason: str | None


ClassificationQueueFilter = Literal[
    "needs_attention",
    "pending",
    "awaiting_review",
    "ambiguous",
    "unsupported",
    "assignment_gap",
    "all",
]


class ClassificationQueueSymbolRead(BaseModel):
    """Exchange listing summary for a company in the classification review queue."""

    security_id: UUID
    exchange: ExchangeCode
    symbol: str
    bse_security_code: str | None = None
    isin: str | None = None


class ClassificationQueueItemRead(BaseModel):
    """Single company entry in the paginated classification review queue."""

    company_id: UUID
    legal_name: str
    common_name: str
    isin: str | None = None
    symbols: list[ClassificationQueueSymbolRead] = Field(default_factory=list)
    sector: str | None = None
    industry: str | None = None
    classification_status: ClassificationStatus
    review_status: ClassificationReviewStatus
    classification_source: ClassificationSourceKind | None = None
    onboarding_state: OnboardingState
    assignment_status: AssignmentStatus
    applicable_template_id: str | None = None
    active_assignment_id: UUID | None = None
    active_assignment_count: int = 0
    has_assignment_gap: bool = False
    source_provider_name: str | None = None
    source_licensing_status: str | None = None
    source_reference: str | None = None
    raw_reported_text: str | None = None
    submitted_record: dict[str, Any] | None = None
    reviewed_by: str | None = None
    review_notes: str | None = None
    effective_date: date | None = None
    blocking_reason: str | None = None
    attention_reasons: list[str] = Field(default_factory=list)


class ClassificationReviewQueueResponse(BaseModel):
    """Paginated classification review queue response."""

    total: int
    limit: int
    offset: int
    filter: ClassificationQueueFilter
    items: list[ClassificationQueueItemRead]


class ClassificationCoverageRead(BaseModel):
    """Aggregate company classification and research-readiness coverage counts."""

    total_companies: int
    total_securities: int
    classified_companies: int
    pending_companies: int
    verified_classifications: int
    awaiting_review: int
    unsupported_classifications: int
    ambiguous_classifications: int
    active_template_assignments: int
    valid_template_assignments: int = 0
    research_ready_companies: int


class EnrichmentCandidatePreview(BaseModel):
    """Candidate company eligible for profile enrichment."""

    company_id: UUID
    legal_name: str
    common_name: str
    symbols: list[str]
    isins: list[str]
    onboarding_state: OnboardingState


class EnrichmentPreviewResponse(BaseModel):
    """Bounded preview of companies missing classification."""

    total_eligible: int
    limit: int
    exchange: ExchangeCode | None = None
    candidates: list[EnrichmentCandidatePreview]


class EnrichmentRecordInput(BaseModel):
    """Single normalized or reported company classification record in a batch."""

    company_id: UUID | None = None
    isin: str | None = Field(default=None, min_length=12, max_length=12)
    symbol: str | None = Field(default=None, max_length=32)
    legal_name: str | None = Field(default=None, max_length=255)
    sector: str | None = Field(default=None, max_length=120)
    industry: str | None = Field(default=None, max_length=120)
    source_classification_text: str | None = Field(default=None, max_length=2000)
    source_reference: str = Field(min_length=1, max_length=512)
    effective_date: date | None = None
    classification_source: Literal[
        "external_filing",
        "exchange_disclosure",
        "analyst_reviewed",
    ] = "exchange_disclosure"
    require_review: bool | None = None


class BatchEnrichmentRequest(BaseModel):
    """Bounded request to run or dry-run batch company profile enrichment."""

    exchange: ExchangeCode | None = None
    limit: int = Field(default=100, ge=1, le=500)
    dry_run: bool = False
    require_review: bool = True
    auto_assign_template: bool = False
    allow_overwrite_verified: bool = False
    data_source_id: UUID | None = None
    source_reference: str | None = Field(default=None, max_length=512)
    csv_content: str | None = Field(default=None, min_length=1)
    records: list[EnrichmentRecordInput] = Field(default_factory=list)
    assigned_by: str = Field(default="batch_enrichment", min_length=1, max_length=120)

    @model_validator(mode="after")
    def validate_batch_input(self) -> "BatchEnrichmentRequest":
        if not self.csv_content and not self.records:
            raise ValueError("either csv_content or records must be provided")
        if self.csv_content and self.records:
            raise ValueError("provide either csv_content or records, not both")
        if len(self.records) > self.limit:
            raise ValueError(
                f"records count ({len(self.records)}) exceeds batch limit ({self.limit})"
            )
        return self


class BatchEnrichmentItemResult(BaseModel):
    """Outcome for a single company/record in a batch enrichment run."""

    row_number: int
    company_id: UUID | None = None
    isin: str | None = None
    symbol: str | None = None
    status: Literal[
        "accepted",
        "awaiting_review",
        "unsupported",
        "ambiguous",
        "unchanged",
        "skipped_protected",
        "rejected",
    ]
    onboarding_state: OnboardingState | None = None
    applicable_template_id: str | None = None
    reason: str | None = None


class BatchEnrichmentReport(BaseModel):
    """Result summary for a controlled batch company-profile enrichment run."""

    batch_id: UUID
    dry_run: bool
    duplicate_retrieval_skipped: bool = False
    data_source_id: UUID | None = None
    retrieval_id: UUID | None = None
    raw_payload_id: UUID | None = None
    payload_checksum: str
    total_records: int
    processed_count: int
    accepted_count: int
    awaiting_review_count: int
    unsupported_count: int
    ambiguous_count: int
    unchanged_count: int
    skipped_protected_count: int
    rejected_count: int
    assigned_templates_count: int
    items: list[BatchEnrichmentItemResult] = Field(default_factory=list)
    created_at: datetime


class BatchEnrichmentSummary(BaseModel):
    """Summary of a persisted batch enrichment run."""

    batch_id: UUID
    dry_run: bool
    payload_checksum: str
    total_records: int
    accepted_count: int
    awaiting_review_count: int
    unsupported_count: int
    ambiguous_count: int
    rejected_count: int
    assigned_templates_count: int
    created_at: datetime


class CompanyDataCoverageRead(BaseModel):
    """Persisted upstream and analytical data coverage counts for a company."""

    financial_periods_count: int
    latest_period_end: date | None = None
    reporting_bases: list[str] = Field(default_factory=list)
    market_observations_count: int
    latest_trading_date: date | None = None
    ratio_results_count: int
    growth_results_count: int
    technical_indicators_count: int
    valuation_runs_count: int
    eligible_valuation_runs_count: int
    risk_assessment_runs_count: int
    framework_assessment_runs_count: int
    research_report_runs_count: int


class CompanyResearchProfileRead(BaseModel):
    """Unified company classification, data coverage, and report-readiness profile."""

    classification: CompanyClassificationRead
    data_coverage: CompanyDataCoverageRead
    expected_report_outcome: Literal["complete_eligible", "partial_eligible", "blocked"]
    report_readiness_notes: list[str] = Field(default_factory=list)


class TemplateBreakdownRead(BaseModel):
    """Coverage breakdown for a single sector template or unassigned bucket."""

    template_id: str
    companies_count: int
    research_ready_count: int
    with_financials_count: int
    with_market_data_count: int


class ResearchCoverageReportRead(BaseModel):
    """Reproducible universe coverage report across the persisted security master."""

    total_searchable_companies: int
    total_searchable_securities: int
    companies_with_resolved_identity: int
    classified_companies: int
    awaiting_review_companies: int
    companies_with_applicable_template: int
    companies_with_financial_data: int
    companies_with_market_data: int
    complete_report_eligible_companies: int
    partial_report_eligible_companies: int
    legitimately_blocked_companies: int
    by_template: list[TemplateBreakdownRead] = Field(default_factory=list)
