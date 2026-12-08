"""SQLAlchemy model for persisted deterministic fundamental ratio results."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class RatioResult(Base):
    """Persisted fundamental ratio output with inputs, quality refs, and method."""

    __tablename__ = "ratio_results"
    __table_args__ = (
        UniqueConstraint(
            "financial_period_id",
            "ratio_id",
            "calculation_method",
            name="uq_ratio_results_period_ratio_method",
        ),
        CheckConstraint(
            "status IN ('calculated', 'insufficient_data', 'not_calculable', 'blocked_by_quality')",
            name="ck_ratio_results_status",
        ),
        CheckConstraint(
            "calculation_method IN ('flow', 'point_in_time', 'average_balance')",
            name="ck_ratio_results_method",
        ),
        CheckConstraint(
            "period_frequency IN ('quarterly', 'half_yearly', 'annual')",
            name="ck_ratio_results_frequency",
        ),
        CheckConstraint(
            "reporting_basis IN ('standalone', 'consolidated')",
            name="ck_ratio_results_basis",
        ),
        Index("ix_ratio_results_company_ratio", "company_id", "ratio_id"),
        Index("ix_ratio_results_period_id", "financial_period_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    financial_period_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("financial_periods.id", ondelete="CASCADE"),
        nullable=False,
    )
    ratio_id: Mapped[str] = mapped_column(String(48), nullable=False)
    category: Mapped[str] = mapped_column(String(24), nullable=False)
    ratio_value: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    calculation_method: Mapped[str] = mapped_column(String(24), nullable=False)
    period_frequency: Mapped[str] = mapped_column(String(16), nullable=False)
    reporting_basis: Mapped[str] = mapped_column(String(16), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    unit: Mapped[str] = mapped_column(String(24), nullable=False)
    inputs_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    validation_refs_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    catalogue_version: Mapped[str] = mapped_column(String(32), nullable=False)
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    calculated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
