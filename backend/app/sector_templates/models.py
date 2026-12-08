"""SQLAlchemy model for persisted, auditable company sector-template assignments."""

from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class SectorTemplateAssignment(Base):
    """Auditable assignment and reassignment history of a sector template to a company."""

    __tablename__ = "sector_template_assignments"
    __table_args__ = (
        CheckConstraint(
            "template_id IN ('non_financial_operating_company', 'lender_nbfc')",
            name="ck_sector_template_assignments_template_id",
        ),
        CheckConstraint(
            "previous_template_id IS NULL OR previous_template_id IN "
            "('non_financial_operating_company', 'lender_nbfc')",
            name="ck_sector_template_assignments_prev_template_id",
        ),
        CheckConstraint(
            "assignment_source IN ('manual', 'exact_classification', 'system')",
            name="ck_sector_template_assignments_source",
        ),
        Index(
            "uq_sector_template_assignments_one_current",
            "company_id",
            unique=True,
            sqlite_where=text("is_current = 1"),
            postgresql_where=text("is_current IS TRUE"),
        ),
        Index(
            "ix_sector_template_assignments_company_effective",
            "company_id",
            "effective_date",
            "changed_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    template_id: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_template_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    template_definition_version: Mapped[str] = mapped_column(String(32), nullable=False)
    template_revision: Mapped[str] = mapped_column(String(32), nullable=False)
    template_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    assignment_reason: Mapped[str] = mapped_column(Text, nullable=False)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    assigned_by: Mapped[str] = mapped_column(String(120), nullable=False, default="system")
    assignment_source: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
