"""SQLAlchemy models for corporate actions and adjusted-observation traceability."""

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
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class CorporateAction(Base):
    """Normalized corporate action linked to security and T06 provenance."""

    __tablename__ = "corporate_actions"
    __table_args__ = (
        UniqueConstraint(
            "security_id",
            "ex_date",
            "action_type",
            name="uq_corp_actions_sec_ex_type",
        ),
        CheckConstraint("exchange IN ('NSE', 'BSE')", name="ck_corp_actions_exchange"),
        CheckConstraint(
            "action_type IN ('SPLIT', 'BONUS', 'DIVIDEND', 'RIGHTS', 'OTHER')",
            name="ck_corp_actions_type",
        ),
        CheckConstraint(
            "verification_status IN ('verified', 'unverified', 'rejected')",
            name="ck_corp_actions_verification",
        ),
        CheckConstraint(
            "(ratio_numerator IS NULL OR ratio_numerator > 0) "
            "AND (ratio_denominator IS NULL OR ratio_denominator > 0)",
            name="ck_corp_actions_positive_ratios",
        ),
        CheckConstraint(
            "(cash_amount IS NULL OR cash_amount > 0) "
            "AND (offer_price IS NULL OR offer_price > 0)",
            name="ck_corp_actions_positive_amounts",
        ),
        Index("ix_corp_actions_security_ex_date", "security_id", "ex_date"),
        Index("ix_corp_actions_retrieval_id", "retrieval_id"),
        Index("ix_corp_actions_normalized_record_id", "normalized_record_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    security_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("securities.id", ondelete="RESTRICT"),
        nullable=False,
    )
    exchange: Mapped[str] = mapped_column(String(10), nullable=False)
    action_type: Mapped[str] = mapped_column(String(24), nullable=False)
    announcement_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    ex_date: Mapped[date] = mapped_column(Date, nullable=False)
    record_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    ratio_numerator: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    ratio_denominator: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    cash_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    offer_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    unit: Mapped[str] = mapped_column(String(32), nullable=False, default="SHARES_RATIO")
    verification_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="unverified"
    )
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


class MarketObservationAdjustment(Base):
    """Traceability link from an adjusted observation to its raw bar and corporate action."""

    __tablename__ = "market_observation_adjustments"
    __table_args__ = (
        CheckConstraint("price_factor > 0", name="ck_obs_adj_positive_price_factor"),
        CheckConstraint("volume_factor > 0", name="ck_obs_adj_positive_volume_factor"),
        Index("ix_obs_adj_adjusted_obs_id", "adjusted_observation_id"),
        Index("ix_obs_adj_source_obs_id", "source_observation_id"),
        Index("ix_obs_adj_corp_action_id", "corporate_action_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    adjusted_observation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("market_observations.id", ondelete="CASCADE"),
        nullable=False,
    )
    source_observation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("market_observations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    corporate_action_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("corporate_actions.id", ondelete="RESTRICT"),
        nullable=True,
    )
    price_factor: Mapped[Decimal] = mapped_column(Numeric(18, 10), nullable=False)
    volume_factor: Mapped[Decimal] = mapped_column(Numeric(18, 10), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
