"""SQLAlchemy model for persisted financial data quality validation results."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ValidationResult(Base):
    """Deterministic data-quality check result for a period, line item, or company."""

    __tablename__ = "validation_results"
    __table_args__ = (
        CheckConstraint(
            "entity_type IN ('financial_period', 'company')",
            name="ck_validation_results_entity_type",
        ),
        CheckConstraint(
            "severity IN ('info', 'warning', 'error')",
            name="ck_validation_results_severity",
        ),
        CheckConstraint(
            "status IN ('passed', 'failed', 'insufficient_data')",
            name="ck_validation_results_status",
        ),
        Index("ix_validation_results_entity", "entity_type", "entity_id"),
        Index("ix_validation_results_company_id", "company_id"),
        Index("ix_validation_results_period_id", "financial_period_id"),
        Index("ix_validation_results_rule_id", "rule_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    company_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    financial_period_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("financial_periods.id", ondelete="CASCADE"),
        nullable=True,
    )
    financial_line_item_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("financial_line_items.id", ondelete="CASCADE"),
        nullable=True,
    )
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_set_id: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    observed_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    expected_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    validated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
