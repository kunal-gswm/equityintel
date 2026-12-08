"""SQLAlchemy model for append-only valuation runs and audit snapshots."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ValuationRun(Base):
    """Append-only persisted valuation calculation with immutable input/assumption snapshots."""

    __tablename__ = "valuation_runs"
    __table_args__ = (
        CheckConstraint(
            "method_id IN ('pe', 'pb', 'fcff_dcf', 'residual_income')",
            name="ck_valuation_runs_method_id",
        ),
        CheckConstraint(
            "suitability_tier IN ('primary', 'eligible', 'secondary', 'limited', 'unsuitable')",
            name="ck_valuation_runs_suitability_tier",
        ),
        CheckConstraint(
            "status IN ('calculated', 'insufficient_data', 'blocked_by_quality', "
            "'not_calculable', 'unsuitable')",
            name="ck_valuation_runs_status",
        ),
        CheckConstraint(
            "adjustment_policy IS NULL OR adjustment_policy IN "
            "('unadjusted', 'split_bonus_adjusted', 'total_return_adjusted')",
            name="ck_valuation_runs_adjustment_policy",
        ),
        Index("ix_valuation_runs_company_date", "company_id", "valuation_date"),
        Index("ix_valuation_runs_company_method", "company_id", "method_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    security_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("securities.id", ondelete="RESTRICT"),
        nullable=True,
    )
    financial_period_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("financial_periods.id", ondelete="RESTRICT"),
        nullable=True,
    )
    template_assignment_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("sector_template_assignments.id", ondelete="RESTRICT"),
        nullable=True,
    )
    template_id: Mapped[str] = mapped_column(String(64), nullable=False)
    template_revision: Mapped[str] = mapped_column(String(32), nullable=False)
    suitability_tier: Mapped[str] = mapped_column(String(24), nullable=False)
    method_id: Mapped[str] = mapped_column(String(32), nullable=False)
    formula_version: Mapped[str] = mapped_column(String(32), nullable=False)
    valuation_date: Mapped[date] = mapped_column(Date, nullable=False)
    price_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    adjustment_policy: Mapped[str | None] = mapped_column(String(24), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    enterprise_value: Mapped[Decimal | None] = mapped_column(Numeric(20, 4), nullable=True)
    equity_value: Mapped[Decimal | None] = mapped_column(Numeric(20, 4), nullable=True)
    intrinsic_value_per_share: Mapped[Decimal | None] = mapped_column(
        Numeric(20, 4), nullable=True
    )
    multiple_value: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    reported_inputs_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    derived_metrics_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    assumptions_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    assumption_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    outputs_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    sensitivity_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    missing_inputs_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    warnings_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    limitations_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    validation_refs_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False, default="system")
    calculated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
