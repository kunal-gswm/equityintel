"""SQLAlchemy model for persisted technical indicator results."""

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
    Integer,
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


class TechnicalIndicatorResult(Base):
    """Persisted technical indicator value(s) for a security and trading date."""

    __tablename__ = "technical_indicator_results"
    __table_args__ = (
        UniqueConstraint(
            "security_id",
            "trading_date",
            "indicator_id",
            "parameter_key",
            "adjustment_policy",
            name="uq_tech_ind_sec_date_id_params_adj",
        ),
        CheckConstraint(
            "adjustment_policy IN ('unadjusted', 'split_bonus_adjusted')",
            name="ck_tech_ind_adjustment_policy",
        ),
        CheckConstraint(
            "status IN ('calculated', 'insufficient_data', 'not_calculable')",
            name="ck_tech_ind_status",
        ),
        Index("ix_tech_ind_sec_id_date", "security_id", "indicator_id", "trading_date"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    security_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("securities.id", ondelete="RESTRICT"),
        nullable=False,
    )
    data_source_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("data_sources.id", ondelete="RESTRICT"),
        nullable=False,
    )
    trading_date: Mapped[date] = mapped_column(Date, nullable=False)
    indicator_id: Mapped[str] = mapped_column(String(40), nullable=False)
    parameter_key: Mapped[str] = mapped_column(String(64), nullable=False)
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    adjustment_policy: Mapped[str] = mapped_column(String(24), nullable=False)
    value: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    components_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    unit: Mapped[str] = mapped_column(String(24), nullable=False)
    input_start_date: Mapped[date] = mapped_column(Date, nullable=False)
    input_end_date: Mapped[date] = mapped_column(Date, nullable=False)
    observation_count: Mapped[int] = mapped_column(Integer, nullable=False)
    retrieval_refs_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    catalogue_version: Mapped[str] = mapped_column(String(32), nullable=False)
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    calculated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
