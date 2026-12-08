"""Create market_observations table for daily OHLCV bars.

Revision ID: 0004_market_observations
Revises: 0003_source_registry_and_provenance
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_market_observations"
down_revision: str | Sequence[str] | None = "0003_source_registry_and_provenance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "market_observations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("security_id", sa.Uuid(), nullable=False),
        sa.Column("data_source_id", sa.Uuid(), nullable=False),
        sa.Column("retrieval_id", sa.Uuid(), nullable=False),
        sa.Column("normalized_record_id", sa.Uuid(), nullable=False),
        sa.Column("trading_date", sa.Date(), nullable=False),
        sa.Column("open", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("high", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("low", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("close", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("volume", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("price_unit", sa.String(length=24), nullable=False),
        sa.Column("adjustment_policy", sa.String(length=24), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "adjustment_policy IN ('unadjusted', 'split_bonus_adjusted', 'total_return_adjusted')",
            name="ck_market_obs_adjustment_policy",
        ),
        sa.CheckConstraint(
            "high >= low AND high >= open AND high >= close",
            name="ck_market_obs_ohlc_high",
        ),
        sa.CheckConstraint(
            "low <= open AND low <= close",
            name="ck_market_obs_ohlc_low",
        ),
        sa.CheckConstraint("volume >= 0", name="ck_market_obs_non_negative_volume"),
        sa.CheckConstraint(
            "open > 0 AND high > 0 AND low > 0 AND close > 0",
            name="ck_market_obs_positive_prices",
        ),
        sa.ForeignKeyConstraint(["data_source_id"], ["data_sources.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["normalized_record_id"], ["normalized_records.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["retrieval_id"], ["source_retrievals.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["security_id"], ["securities.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "security_id",
            "trading_date",
            "data_source_id",
            "adjustment_policy",
            name="uq_market_obs_sec_date_source_adj",
        ),
    )
    op.create_index(
        "ix_market_obs_normalized_record_id",
        "market_observations",
        ["normalized_record_id"],
        unique=False,
    )
    op.create_index(
        "ix_market_obs_retrieval_id", "market_observations", ["retrieval_id"], unique=False
    )
    op.create_index(
        "ix_market_obs_security_date",
        "market_observations",
        ["security_id", "trading_date"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_market_obs_security_date", table_name="market_observations")
    op.drop_index("ix_market_obs_retrieval_id", table_name="market_observations")
    op.drop_index("ix_market_obs_normalized_record_id", table_name="market_observations")
    op.drop_table("market_observations")
