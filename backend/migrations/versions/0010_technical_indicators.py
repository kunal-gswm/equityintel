"""Create technical_indicator_results table.

Revision ID: 0010_technical_indicators
Revises: 0009_growth_results
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010_technical_indicators"
down_revision: str | Sequence[str] | None = "0009_growth_results"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "technical_indicator_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("security_id", sa.Uuid(), nullable=False),
        sa.Column("data_source_id", sa.Uuid(), nullable=False),
        sa.Column("trading_date", sa.Date(), nullable=False),
        sa.Column("indicator_id", sa.String(length=40), nullable=False),
        sa.Column("parameter_key", sa.String(length=64), nullable=False),
        sa.Column("parameters_json", sa.JSON(), nullable=False),
        sa.Column("adjustment_policy", sa.String(length=24), nullable=False),
        sa.Column("value", sa.Numeric(precision=20, scale=6), nullable=True),
        sa.Column("components_json", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("unit", sa.String(length=24), nullable=False),
        sa.Column("input_start_date", sa.Date(), nullable=False),
        sa.Column("input_end_date", sa.Date(), nullable=False),
        sa.Column("observation_count", sa.Integer(), nullable=False),
        sa.Column("retrieval_refs_json", sa.JSON(), nullable=False),
        sa.Column("catalogue_version", sa.String(length=32), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("calculated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "adjustment_policy IN ('unadjusted', 'split_bonus_adjusted')",
            name="ck_tech_ind_adjustment_policy",
        ),
        sa.CheckConstraint(
            "status IN ('calculated', 'insufficient_data', 'not_calculable')",
            name="ck_tech_ind_status",
        ),
        sa.ForeignKeyConstraint(["data_source_id"], ["data_sources.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["security_id"], ["securities.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "security_id",
            "trading_date",
            "indicator_id",
            "parameter_key",
            "adjustment_policy",
            name="uq_tech_ind_sec_date_id_params_adj",
        ),
    )
    op.create_index(
        "ix_tech_ind_sec_id_date",
        "technical_indicator_results",
        ["security_id", "indicator_id", "trading_date"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_tech_ind_sec_id_date", table_name="technical_indicator_results")
    op.drop_table("technical_indicator_results")
