"""SQLAlchemy models for data sources, retrievals, raw payloads, and normalized records."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class DataSource(Base):
    """Registered external or primary data source with explicit licensing metadata."""

    __tablename__ = "data_sources"
    __table_args__ = (
        UniqueConstraint("provider_name", name="uq_data_sources_provider_name"),
        CheckConstraint(
            "source_type IN ('EXCHANGE_FILING', 'REGULATORY_FILING', 'COMPANY_FILING', "
            "'MARKET_DATA', 'CORPORATE_ACTION', 'REFERENCE_MASTER', 'MACRO_OFFICIAL', "
            "'NEWS', 'OTHER')",
            name="ck_data_sources_type",
        ),
        CheckConstraint(
            "licensing_status IN ('permitted', 'restricted', 'prohibited', 'unknown')",
            name="ck_data_sources_licensing_status",
        ),
        CheckConstraint(
            "expected_freshness_hours IS NULL OR expected_freshness_hours > 0",
            name="ck_data_sources_freshness_hours",
        ),
        Index("ix_data_sources_licensing_status", "licensing_status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    provider_name: Mapped[str] = mapped_column(String(120), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    reference_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    licensing_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="unknown"
    )
    terms_reference: Mapped[str | None] = mapped_column(String(512), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    expected_freshness_hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )

    retrievals: Mapped[list["SourceRetrieval"]] = relationship(
        back_populates="data_source",
        passive_deletes=True,
    )


class SourceRetrieval(Base):
    """Audit record of a single retrieval attempt from a registered data source."""

    __tablename__ = "source_retrievals"
    __table_args__ = (
        CheckConstraint(
            "retrieval_status IN ('succeeded', 'failed', 'partial')",
            name="ck_source_retrievals_status",
        ),
        CheckConstraint(
            "(retrieval_status != 'failed') OR "
            "(error_detail IS NOT NULL AND error_detail != '')",
            name="ck_source_retrievals_failed_error",
        ),
        Index("ix_source_retrievals_data_source_id", "data_source_id"),
        Index("ix_source_retrievals_security_id", "security_id"),
        Index("ix_source_retrievals_retrieved_at", "retrieved_at"),
        Index("ix_source_retrievals_status", "retrieval_status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    data_source_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("data_sources.id", ondelete="RESTRICT"),
        nullable=False,
    )
    security_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("securities.id", ondelete="RESTRICT"),
        nullable=True,
    )
    retrieved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retrieval_status: Mapped[str] = mapped_column(String(24), nullable=False)
    source_reference: Mapped[str | None] = mapped_column(String(512), nullable=True)
    payload_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    data_source: Mapped[DataSource] = relationship(back_populates="retrievals")
    raw_payload: Mapped["RawPayload | None"] = relationship(
        back_populates="retrieval",
        passive_deletes=True,
    )


class RawPayload(Base):
    """Immutable original payload captured during a source retrieval."""

    __tablename__ = "raw_payloads"
    __table_args__ = (
        UniqueConstraint("retrieval_id", name="uq_raw_payloads_retrieval_id"),
        CheckConstraint("byte_size >= 0", name="ck_raw_payloads_byte_size"),
        Index("ix_raw_payloads_checksum", "payload_checksum"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    retrieval_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("source_retrievals.id", ondelete="RESTRICT"),
        nullable=False,
    )
    content_type: Mapped[str] = mapped_column(String(120), nullable=False)
    raw_content: Mapped[str] = mapped_column(Text, nullable=False)
    payload_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    retrieval: Mapped[SourceRetrieval] = relationship(back_populates="raw_payload")


class NormalizedRecord(Base):
    """Normalized record linked to its source, retrieval, raw payload, and transformation."""

    __tablename__ = "normalized_records"
    __table_args__ = (
        CheckConstraint(
            "normalization_status IN ('normalized', 'partial', 'failed', 'stale')",
            name="ck_normalized_records_status",
        ),
        Index("ix_normalized_records_data_source_id", "data_source_id"),
        Index("ix_normalized_records_retrieval_id", "retrieval_id"),
        Index("ix_normalized_records_raw_payload_id", "raw_payload_id"),
        Index("ix_normalized_records_security_id", "security_id"),
        Index("ix_normalized_records_domain", "record_domain"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    data_source_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("data_sources.id", ondelete="RESTRICT"),
        nullable=False,
    )
    retrieval_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("source_retrievals.id", ondelete="RESTRICT"),
        nullable=False,
    )
    raw_payload_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("raw_payloads.id", ondelete="RESTRICT"),
        nullable=False,
    )
    security_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("securities.id", ondelete="RESTRICT"),
        nullable=True,
    )
    record_domain: Mapped[str] = mapped_column(String(40), nullable=False)
    transformation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    transformed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    normalization_status: Mapped[str] = mapped_column(String(24), nullable=False)
    normalized_data_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    data_source: Mapped[DataSource] = relationship()
    retrieval: Mapped[SourceRetrieval] = relationship()
    raw_payload: Mapped[RawPayload] = relationship()
