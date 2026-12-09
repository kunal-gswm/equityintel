"""SQLAlchemy models for append-only risk assessment runs and risk register entries."""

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


class RiskAssessmentRun(Base):
    """Append-only company risk assessment run with input/assumption/stress snapshots."""

    __tablename__ = "risk_assessment_runs"
    __table_args__ = (
        Index("ix_risk_assessment_runs_company_date", "company_id", "assessment_date"),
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
    assessment_date: Mapped[date] = mapped_column(Date, nullable=False)
    rule_set_id: Mapped[str] = mapped_column(String(64), nullable=False)
    assumptions_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    assumption_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    stress_results_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    validation_refs_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    limitations_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False, default="system")
    assessed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    entries: Mapped[list["RiskRegisterEntry"]] = relationship(
        back_populates="assessment_run",
        cascade="all, delete-orphan",
        order_by="RiskRegisterEntry.category.asc(), RiskRegisterEntry.rule_id.asc()",
    )


class RiskRegisterEntry(Base):
    """Individual evidence-linked risk item within an append-only RiskAssessmentRun."""

    __tablename__ = "risk_register_entries"
    __table_args__ = (
        UniqueConstraint(
            "assessment_run_id",
            "rule_id",
            name="uq_risk_entries_run_rule",
        ),
        CheckConstraint(
            "category IN ('financial', 'business', 'market', 'governance', "
            "'liquidity', 'credit', 'macro')",
            name="ck_risk_entries_category",
        ),
        CheckConstraint(
            "assessment_status IN ('assessed', 'missing_evidence', "
            "'not_applicable', 'unable_to_assess')",
            name="ck_risk_entries_status",
        ),
        CheckConstraint(
            "likelihood IN ('low', 'medium', 'high', 'unknown')",
            name="ck_risk_entries_likelihood",
        ),
        CheckConstraint(
            "impact IN ('low', 'medium', 'high', 'unknown')",
            name="ck_risk_entries_impact",
        ),
        Index("ix_risk_entries_company_cat", "company_id", "category"),
        Index("ix_risk_entries_run_id", "assessment_run_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    assessment_run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("risk_assessment_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    company_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    category: Mapped[str] = mapped_column(String(24), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    sector_applicability: Mapped[str] = mapped_column(String(64), nullable=False)
    assessment_status: Mapped[str] = mapped_column(String(24), nullable=False)
    likelihood: Mapped[str] = mapped_column(String(16), nullable=False)
    impact: Mapped[str] = mapped_column(String(16), nullable=False)
    evidence_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    evidence_period_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    evidence_price_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    provenance_refs_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    monitoring_indicators_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    trigger_conditions: Mapped[str] = mapped_column(Text, nullable=False)
    stress_assumptions_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    missing_evidence_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    rule_set_id: Mapped[str] = mapped_column(String(64), nullable=False)
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    assessed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    assessment_run: Mapped["RiskAssessmentRun"] = relationship(back_populates="entries")
