"""SQLAlchemy model for normalized daily OHLCV market observations."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class MarketObservation(Base):
    """Normalized daily OHLCV bar linked to security and T06 provenance."""

    __tablename__ = "market_observations"
    __table_args__ = (
        UniqueConstraint(
            "security_id",
            "trading_date",
            "data_source_id",
            "adjustment_policy",
            name="uq_market_obs_sec_date_source_adj",
        ),
        CheckConstraint(
            "open > 0 AND high > 0 AND low > 0 AND close > 0",
            name="ck_market_obs_positive_prices",
        ),
        CheckConstraint("volume >= 0", name="ck_market_obs_non_negative_volume"),
        CheckConstraint(
            "high >= low AND high >= open AND high >= close",
            name="ck_market_obs_ohlc_high",
        ),
        CheckConstraint(
            "low <= open AND low <= close",
            name="ck_market_obs_ohlc_low",
        ),
        CheckConstraint(
            "adjustment_policy IN ('unadjusted', 'split_bonus_adjusted', 'total_return_adjusted')",
            name="ck_market_obs_adjustment_policy",
        ),
        Index("ix_market_obs_security_date", "security_id", "trading_date"),
        Index("ix_market_obs_retrieval_id", "retrieval_id"),
        Index("ix_market_obs_normalized_record_id", "normalized_record_id"),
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
    trading_date: Mapped[date] = mapped_column(Date, nullable=False)
    open: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    high: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    low: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    close: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    volume: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    price_unit: Mapped[str] = mapped_column(
        String(24), nullable=False, default="INR_PER_SHARE"
    )
    adjustment_policy: Mapped[str] = mapped_column(
        String(24), nullable=False, default="unadjusted"
    )
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
