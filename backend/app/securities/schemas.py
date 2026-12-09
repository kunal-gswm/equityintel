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
