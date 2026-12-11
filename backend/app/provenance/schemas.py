"""Pydantic schemas for source registry and provenance endpoints."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SourceType = Literal[
    "EXCHANGE_FILING",
    "REGULATORY_FILING",
    "COMPANY_FILING",
    "MARKET_DATA",
    "CORPORATE_ACTION",
    "REFERENCE_MASTER",
    "MACRO_OFFICIAL",
    "NEWS",
    "OTHER",
]
LicensingStatus = Literal["permitted", "restricted", "prohibited", "unknown"]
RetrievalStatus = Literal["succeeded", "failed", "partial"]
NormalizationStatus = Literal["normalized", "partial", "failed", "stale"]
FreshnessStatus = Literal["fresh", "stale", "unknown_schedule", "failed"]


class DataSourceCreate(BaseModel):
    """Request payload to register a data source/provider."""

    provider_name: str = Field(min_length=1, max_length=120)
    source_type: SourceType
    reference_url: str | None = Field(default=None, max_length=512)
    licensing_status: LicensingStatus = "unknown"
    terms_reference: str | None = Field(default=None, max_length=512)
    description: str | None = None
    expected_freshness_hours: int | None = Field(default=None, gt=0)
    is_active: bool = True

    @field_validator("provider_name")
    @classmethod
    def strip_provider_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("provider_name must not be blank")
        return cleaned


class DataSourceRead(BaseModel):
    """Serialized data source record."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    provider_name: str
    source_type: SourceType
    reference_url: str | None
    licensing_status: LicensingStatus
    terms_reference: str | None
    description: str | None
    expected_freshness_hours: int | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class RawPayloadCreate(BaseModel):
    """Inline raw payload captured with a retrieval."""

    content_type: str = Field(min_length=1, max_length=120)
    raw_content: str
    expected_checksum: str | None = Field(default=None, min_length=64, max_length=64)

    @field_validator("content_type")
    @classmethod
    def strip_content_type(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("content_type must not be blank")
        return cleaned

    @field_validator("expected_checksum")
    @classmethod
    def normalize_checksum(cls, value: str | None) -> str | None:
        return value.strip().lower() if value is not None else None


class RawPayloadRead(BaseModel):
    """Serialized immutable raw payload metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    retrieval_id: UUID
    content_type: str
    raw_content: str
    payload_checksum: str
    byte_size: int
    created_at: datetime


class SourceRetrievalCreate(BaseModel):
    """Request payload to record a source retrieval event."""

    data_source_id: UUID
    security_id: UUID | None = None
    retrieved_at: datetime | None = None
    published_at: datetime | None = None
    retrieval_status: RetrievalStatus
    source_reference: str | None = Field(default=None, max_length=512)
    error_detail: str | None = None
    metadata_json: dict[str, Any] | None = None
    raw_payload: RawPayloadCreate | None = None

    @model_validator(mode="after")
    def validate_status_fields(self) -> "SourceRetrievalCreate":
        if self.retrieval_status == "failed":
            if not self.error_detail or not self.error_detail.strip():
                raise ValueError("error_detail is required when retrieval_status is 'failed'")
        return self


class SourceRetrievalRead(BaseModel):
    """Serialized retrieval record with freshness and unknown-timestamp indicators."""

    id: UUID
    data_source_id: UUID
    security_id: UUID | None
    retrieved_at: datetime
    published_at: datetime | None
    retrieval_status: RetrievalStatus
    source_reference: str | None
    payload_checksum: str | None
    error_detail: str | None
    metadata_json: dict[str, Any] | None
    created_at: datetime
    has_unknown_publication_time: bool
    is_stale: bool
    freshness_status: FreshnessStatus
    raw_payload_id: UUID | None


class NormalizedRecordCreate(BaseModel):
    """Request payload to record a normalized output linked to provenance."""

    data_source_id: UUID
    retrieval_id: UUID
    raw_payload_id: UUID
    security_id: UUID | None = None
    record_domain: str = Field(min_length=1, max_length=40)
    transformation_id: str = Field(min_length=1, max_length=64)
    transformed_at: datetime | None = None
    normalization_status: NormalizationStatus = "normalized"
    normalized_data_json: dict[str, Any]
    notes: str | None = None

    @field_validator("record_domain", "transformation_id")
    @classmethod
    def strip_required_label(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("value must not be blank")
        return cleaned


class NormalizedRecordRead(BaseModel):
    """Serialized normalized record."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    data_source_id: UUID
    retrieval_id: UUID
    raw_payload_id: UUID
    security_id: UUID | None
    record_domain: str
    transformation_id: str
    transformed_at: datetime
    normalization_status: NormalizationStatus
    normalized_data_json: dict[str, Any]
    notes: str | None
    created_at: datetime


class ProvenanceTraceRead(BaseModel):
    """Full provenance trace for a normalized record."""

    record: NormalizedRecordRead
    data_source: DataSourceRead
    retrieval: SourceRetrievalRead
    raw_payload: RawPayloadRead
