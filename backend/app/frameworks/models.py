"""SQLAlchemy models for append-only investor-principle framework assessments."""

from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class FrameworkAssessmentRun(Base):
    """Append-only investor-principle assessment run with catalogue/template snapshots."""

    __tablename__ = "framework_assessment_runs"
    __table_args__ = (
        Index("ix_framework_runs_company_date", "company_id", "assessment_date"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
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
    assessment_date: Mapped[date] = mapped_column(Date, nullable=False)
    catalogue_version: Mapped[str] = mapped_column(String(32), nullable=False)
    catalogue_revision: Mapped[str] = mapped_column(String(32), nullable=False)
    catalogue_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    not_applicable_criteria_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False
    )
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    limitations_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False, default="system")
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    results: Mapped[list["FrameworkCriterionResult"]] = relationship(
        back_populates="assessment_run",
        cascade="all, delete-orphan",
        order_by="FrameworkCriterionResult.framework_id.asc(), "
        "FrameworkCriterionResult.criterion_id.asc()",
    )


class FrameworkCriterionResult(Base):
    """Criterion-level evaluation result linked to evidence and T10/T06 provenance."""

    __tablename__ = "framework_criterion_results"
    __table_args__ = (
        UniqueConstraint(
            "assessment_run_id",
            "criterion_id",
            name="uq_framework_results_run_criterion",
        ),
        CheckConstraint(
            "framework_id IN ('buffett_inspired', 'graham_inspired', "
            "'lynch_inspired', 'dimon_inspired_risk')",
            name="ck_framework_results_framework_id",
        ),
        CheckConstraint(
            "status IN ('pass', 'concern', 'fail', 'insufficient')",
            name="ck_framework_results_status",
        ),
        Index("ix_framework_results_run_id", "assessment_run_id"),
        Index("ix_framework_results_company_fw", "company_id", "framework_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    assessment_run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("framework_assessment_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    company_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    framework_id: Mapped[str] = mapped_column(String(48), nullable=False)
    criterion_id: Mapped[str] = mapped_column(String(64), nullable=False)
    criterion_name: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    metric_values_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    validation_refs_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    provenance_refs_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    missing_evidence_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    catalogue_revision: Mapped[str] = mapped_column(String(32), nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    assessment_run: Mapped["FrameworkAssessmentRun"] = relationship(back_populates="results")
