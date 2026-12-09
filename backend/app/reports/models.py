"""SQLAlchemy models for persisted non-AI structured research reports (T18)."""

from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    event,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ResearchReportRun(Base):
    """Append-only persisted structured non-AI equity research report."""

    __tablename__ = "research_report_runs"
    __table_args__ = (
        Index("ix_research_reports_company_date", "company_id", "as_of_date"),
        Index("ix_research_reports_checksum", "content_checksum"),
        Index("ix_research_reports_repro_hash", "reproducibility_hash"),
        Index("ix_research_reports_parent_run", "parent_run_id"),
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
    template_revision: Mapped[str] = mapped_column(String(24), nullable=False)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    reporting_basis: Mapped[str | None] = mapped_column(String(16), nullable=True)
    report_catalogue_version: Mapped[str] = mapped_column(String(32), nullable=False)
    report_catalogue_revision: Mapped[str] = mapped_column(String(24), nullable=False)
    input_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    data_coverage_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    missing_data_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    limitations_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    methodology_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    disclaimer: Mapped[str] = mapped_column(Text, nullable=False)
    content_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    parent_run_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("research_report_runs.id", ondelete="RESTRICT"),
        nullable=True,
    )
    scenario_label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reproducibility_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reproducibility_manifest_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON, nullable=True
    )
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    sections: Mapped[list["ResearchReportSection"]] = relationship(
        back_populates="report_run",
        cascade="all, delete-orphan",
        order_by="ResearchReportSection.section_order.asc()",
    )


class ResearchReportSection(Base):
    """Structured section of a persisted non-AI research report."""

    __tablename__ = "research_report_sections"
    __table_args__ = (
        UniqueConstraint(
            "report_run_id",
            "section_key",
            name="uq_research_report_sections_run_key",
        ),
        Index("ix_research_report_sections_run", "report_run_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    report_run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("research_report_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    section_key: Mapped[str] = mapped_column(String(48), nullable=False)
    section_title: Mapped[str] = mapped_column(String(128), nullable=False)
    section_order: Mapped[int] = mapped_column(Integer, nullable=False)
    coverage_status: Mapped[str] = mapped_column(String(24), nullable=False)
    summary_text: Mapped[str] = mapped_column(Text, nullable=False)
    structured_content_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    claims_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    missing_data_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    limitations_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    report_run: Mapped["ResearchReportRun"] = relationship(back_populates="sections")


def _reject_report_mutation(_mapper: Any, _connection: Any, target: Any) -> None:
    raise ValueError(
        f"{type(target).__name__} is append-only and cannot be updated or deleted."
    )


for _immutable_model in (ResearchReportRun, ResearchReportSection):
    event.listen(_immutable_model, "before_update", _reject_report_mutation)
    event.listen(_immutable_model, "before_delete", _reject_report_mutation)
