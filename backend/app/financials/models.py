"""SQLAlchemy models for financial reporting periods and statement line items."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class FinancialPeriod(Base):
    """Reporting period metadata for a company's standalone or consolidated statement."""

    __tablename__ = "financial_periods"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "period_end",
            "reporting_frequency",
            "reporting_basis",
            name="uq_financial_periods_identity",
        ),
        CheckConstraint("period_end >= period_start", name="ck_financial_periods_dates"),
        CheckConstraint(
            "reporting_frequency IN ('quarterly', 'half_yearly', 'annual')",
            name="ck_financial_periods_frequency",
        ),
        CheckConstraint(
            "reporting_basis IN ('standalone', 'consolidated')",
            name="ck_financial_periods_basis",
        ),
        Index("ix_financial_periods_company_end", "company_id", "period_end"),
        Index("ix_financial_periods_retrieval_id", "retrieval_id"),
        Index("ix_financial_periods_normalized_record_id", "normalized_record_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    fiscal_year: Mapped[str] = mapped_column(String(16), nullable=False)
    reporting_frequency: Mapped[str] = mapped_column(String(16), nullable=False)
    reporting_basis: Mapped[str] = mapped_column(String(16), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    filing_reference: Mapped[str | None] = mapped_column(String(512), nullable=True)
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
    normalized_record_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("normalized_records.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )

    line_items: Mapped[list["FinancialLineItem"]] = relationship(
        back_populates="financial_period",
        cascade="all, delete-orphan",
        order_by="FinancialLineItem.statement_type.asc(), FinancialLineItem.metric_key.asc()",
    )


class FinancialLineItem(Base):
    """Reported financial statement line item with original label, unit, and provenance."""

    __tablename__ = "financial_line_items"
    __table_args__ = (
        UniqueConstraint(
            "financial_period_id",
            "statement_type",
            "metric_key",
            name="uq_financial_line_items_period_stmt_metric",
        ),
        CheckConstraint(
            "statement_type IN ('income_statement', 'balance_sheet', 'cash_flow')",
            name="ck_financial_line_items_statement_type",
        ),
        CheckConstraint(
            "unit IN ('units', 'thousands', 'lakhs', 'crores', "
            "'percentage', 'per_share', 'ratio', 'other')",
            name="ck_financial_line_items_unit",
        ),
        Index("ix_financial_line_items_period_id", "financial_period_id"),
        Index("ix_financial_line_items_metric_key", "metric_key"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    financial_period_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("financial_periods.id", ondelete="CASCADE"),
        nullable=False,
    )
    statement_type: Mapped[str] = mapped_column(String(24), nullable=False)
    metric_key: Mapped[str] = mapped_column(String(64), nullable=False)
    original_label: Mapped[str] = mapped_column(String(255), nullable=False)
    reported_value: Mapped[Decimal | None] = mapped_column(Numeric(20, 4), nullable=True)
    unit: Mapped[str] = mapped_column(String(24), nullable=False)
    original_value_text: Mapped[str | None] = mapped_column(String(64), nullable=True)
    original_unit: Mapped[str | None] = mapped_column(String(64), nullable=True)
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
    normalized_record_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("normalized_records.id", ondelete="RESTRICT"),
        nullable=False,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    financial_period: Mapped[FinancialPeriod] = relationship(back_populates="line_items")
