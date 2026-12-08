"""SQLAlchemy models for companies, exchange securities, and symbol history."""

from datetime import UTC, date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Company(Base):
    """Corporate issuer master record independent of exchange listings."""

    __tablename__ = "companies"
    __table_args__ = (
        UniqueConstraint("cin", name="uq_companies_cin"),
        Index("ix_companies_common_name", "common_name"),
        Index("ix_companies_legal_name", "legal_name"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    common_name: Mapped[str] = mapped_column(String(255), nullable=False)
    cin: Mapped[str | None] = mapped_column(String(21), nullable=True)
    sector: Mapped[str | None] = mapped_column(String(120), nullable=True)
    industry: Mapped[str | None] = mapped_column(String(120), nullable=True)
    website: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )

    securities: Mapped[list["Security"]] = relationship(
        back_populates="company",
        passive_deletes=True,
    )


class IsinIssuer(Base):
    """Authoritative mapping from a single ISIN to a single corporate issuer."""

    __tablename__ = "isin_issuers"
    __table_args__ = (
        UniqueConstraint("isin", "company_id", name="uq_isin_issuers_isin_company"),
        Index("ix_isin_issuers_company_id", "company_id"),
    )

    isin: Mapped[str] = mapped_column(String(12), primary_key=True)
    company_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )


class Security(Base):
    """Exchange-specific listed security linked to a single issuer."""

    __tablename__ = "securities"
    __table_args__ = (
        UniqueConstraint(
            "exchange", "symbol", "series", name="uq_securities_exchange_symbol_series"
        ),
        UniqueConstraint("exchange", "isin", name="uq_securities_exchange_isin"),
        UniqueConstraint("exchange", "bse_security_code", name="uq_securities_exchange_bse_code"),
        ForeignKeyConstraint(
            ["isin", "company_id"],
            ["isin_issuers.isin", "isin_issuers.company_id"],
            name="fk_securities_isin_company",
            ondelete="RESTRICT",
        ),
        CheckConstraint("exchange IN ('NSE', 'BSE')", name="ck_securities_exchange"),
        CheckConstraint(
            "security_type IN ('EQUITY', 'PREFERENCE', 'REIT', 'INVIT', 'ETF', 'OTHER')",
            name="ck_securities_type",
        ),
        CheckConstraint(
            "listing_status IN ('ACTIVE', 'SUSPENDED', 'DELISTED')",
            name="ck_securities_listing_status",
        ),
        CheckConstraint(
            "(exchange != 'BSE') OR (bse_security_code IS NOT NULL AND bse_security_code != '')",
            name="ck_securities_bse_code_required",
        ),
        CheckConstraint(
            "(exchange != 'NSE') OR (bse_security_code IS NULL)",
            name="ck_securities_nse_no_bse_code",
        ),
        CheckConstraint(
            "(delisting_date IS NULL) OR (listing_date IS NULL) "
            "OR (delisting_date >= listing_date)",
            name="ck_securities_delisting_after_listing",
        ),
        Index("ix_securities_isin", "isin"),
        Index("ix_securities_symbol", "symbol"),
        Index("ix_securities_bse_code", "bse_security_code"),
        Index("ix_securities_company_id", "company_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    isin: Mapped[str] = mapped_column(String(12), nullable=False)
    exchange: Mapped[str] = mapped_column(String(10), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    bse_security_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    series: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    security_type: Mapped[str] = mapped_column(String(32), nullable=False, default="EQUITY")
    listing_status: Mapped[str] = mapped_column(String(24), nullable=False, default="ACTIVE")
    listing_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    delisting_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )

    company: Mapped[Company] = relationship(back_populates="securities")
    symbol_history: Mapped[list["SecuritySymbolHistory"]] = relationship(
        back_populates="security",
        cascade="all, delete-orphan",
        order_by="SecuritySymbolHistory.effective_date.desc()",
    )


class SecuritySymbolHistory(Base):
    """Historical record of trading symbol changes for a listed security."""

    __tablename__ = "security_symbol_history"
    __table_args__ = (
        UniqueConstraint(
            "security_id",
            "effective_date",
            "old_symbol",
            name="uq_symbol_history_security_effective_old",
        ),
        CheckConstraint("old_symbol != new_symbol", name="ck_symbol_history_changed"),
        Index("ix_symbol_history_old_symbol", "old_symbol"),
        Index("ix_symbol_history_security_id", "security_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    security_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("securities.id", ondelete="CASCADE"),
        nullable=False,
    )
    old_symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    new_symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    security: Mapped[Security] = relationship(back_populates="symbol_history")
