"""SQLAlchemy model for persisted financial growth and trend analytics."""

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


class GrowthResult(Base):
    """Deterministic historical growth calculation between two comparable periods."""

    __tablename__ = "growth_results"
    __table_args__ = (
        UniqueConstraint(
            "current_period_id",
            "comparison_period_id",
            "metric_id",
            "growth_type",
            name="uq_growth_results_periods_metric_type",
        ),
        CheckConstraint(
            "growth_type IN ('qoq', 'yoy', 'hoh', 'annual_yoy')",
            name="ck_growth_results_type",
        ),
        CheckConstraint(
            "reporting_basis IN ('standalone', 'consolidated')",
            name="ck_growth_results_basis",
        ),
        CheckConstraint(
            "status IN ('calculated', 'insufficient_data', 'not_calculable', "
            "'not_meaningful', 'blocked_by_quality')",
            name="ck_growth_results_status",
        ),
        Index("ix_growth_results_company_metric", "company_id", "metric_id"),
        Index("ix_growth_results_current_period", "current_period_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    current_period_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("financial_periods.id", ondelete="CASCADE"),
        nullable=False,
    )
    comparison_period_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("financial_periods.id", ondelete="CASCADE"),
        nullable=True,
    )
    metric_id: Mapped[str] = mapped_column(String(48), nullable=False)
    growth_type: Mapped[str] = mapped_column(String(16), nullable=False)
    reporting_basis: Mapped[str] = mapped_column(String(16), nullable=False)
    current_value: Mapped[Decimal | None] = mapped_column(Numeric(20, 4), nullable=True)
    previous_value: Mapped[Decimal | None] = mapped_column(Numeric(20, 4), nullable=True)
    growth_pct: Mapped[Decimal | None] = mapped_column(Numeric(20, 4), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    unit: Mapped[str | None] = mapped_column(String(24), nullable=True)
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
