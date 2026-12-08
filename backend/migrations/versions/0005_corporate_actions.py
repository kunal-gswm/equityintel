"""Create corporate_actions and market_observation_adjustments tables.

Revision ID: 0005_corporate_actions
Revises: 0004_market_observations
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_corporate_actions"
down_revision: str | Sequence[str] | None = "0004_market_observations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "corporate_actions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("security_id", sa.Uuid(), nullable=False),
        sa.Column("exchange", sa.String(length=10), nullable=False),
        sa.Column("action_type", sa.String(length=24), nullable=False),
        sa.Column("announcement_date", sa.Date(), nullable=True),
        sa.Column("ex_date", sa.Date(), nullable=False),
        sa.Column("record_date", sa.Date(), nullable=True),
        sa.Column("ratio_numerator", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("ratio_denominator", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("cash_amount", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("offer_price", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("verification_status", sa.String(length=24), nullable=False),
        sa.Column("data_source_id", sa.Uuid(), nullable=False),
        sa.Column("retrieval_id", sa.Uuid(), nullable=False),
        sa.Column("normalized_record_id", sa.Uuid(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("exchange IN ('NSE', 'BSE')", name="ck_corp_actions_exchange"),
        sa.CheckConstraint(
            "(cash_amount IS NULL OR cash_amount > 0) "
            "AND (offer_price IS NULL OR offer_price > 0)",
            name="ck_corp_actions_positive_amounts",
        ),
        sa.CheckConstraint(
            "(ratio_numerator IS NULL OR ratio_numerator > 0) "
            "AND (ratio_denominator IS NULL OR ratio_denominator > 0)",
            name="ck_corp_actions_positive_ratios",
        ),
        sa.CheckConstraint(
            "action_type IN ('SPLIT', 'BONUS', 'DIVIDEND', 'RIGHTS', 'OTHER')",
            name="ck_corp_actions_type",
        ),
        sa.CheckConstraint(
            "verification_status IN ('verified', 'unverified', 'rejected')",
            name="ck_corp_actions_verification",
        ),
        sa.ForeignKeyConstraint(["data_source_id"], ["data_sources.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["normalized_record_id"], ["normalized_records.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["retrieval_id"], ["source_retrievals.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["security_id"], ["securities.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "security_id", "ex_date", "action_type", name="uq_corp_actions_sec_ex_type"
        ),
    )
    op.create_index(
        "ix_corp_actions_normalized_record_id",
        "corporate_actions",
        ["normalized_record_id"],
        unique=False,
    )
    op.create_index(
        "ix_corp_actions_retrieval_id", "corporate_actions", ["retrieval_id"], unique=False
    )
    op.create_index(
        "ix_corp_actions_security_ex_date",
        "corporate_actions",
        ["security_id", "ex_date"],
        unique=False,
    )

    op.create_table(
        "market_observation_adjustments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("adjusted_observation_id", sa.Uuid(), nullable=False),
        sa.Column("source_observation_id", sa.Uuid(), nullable=False),
        sa.Column("corporate_action_id", sa.Uuid(), nullable=True),
        sa.Column("price_factor", sa.Numeric(precision=18, scale=10), nullable=False),
        sa.Column("volume_factor", sa.Numeric(precision=18, scale=10), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("price_factor > 0", name="ck_obs_adj_positive_price_factor"),
        sa.CheckConstraint("volume_factor > 0", name="ck_obs_adj_positive_volume_factor"),
        sa.ForeignKeyConstraint(
            ["adjusted_observation_id"], ["market_observations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["corporate_action_id"], ["corporate_actions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["source_observation_id"], ["market_observations.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_obs_adj_adjusted_obs_id",
        "market_observation_adjustments",
        ["adjusted_observation_id"],
        unique=False,
    )
    op.create_index(
        "ix_obs_adj_corp_action_id",
        "market_observation_adjustments",
        ["corporate_action_id"],
        unique=False,
    )
    op.create_index(
        "ix_obs_adj_source_obs_id",
        "market_observation_adjustments",
        ["source_observation_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_obs_adj_source_obs_id", table_name="market_observation_adjustments")
    op.drop_index("ix_obs_adj_corp_action_id", table_name="market_observation_adjustments")
    op.drop_index("ix_obs_adj_adjusted_obs_id", table_name="market_observation_adjustments")
    op.drop_table("market_observation_adjustments")

    op.drop_index("ix_corp_actions_security_ex_date", table_name="corporate_actions")
    op.drop_index("ix_corp_actions_retrieval_id", table_name="corporate_actions")
    op.drop_index("ix_corp_actions_normalized_record_id", table_name="corporate_actions")
    op.drop_table("corporate_actions")
