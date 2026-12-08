"""Create growth_results table for financial growth and trend analytics.

Revision ID: 0009_growth_results
Revises: 0008_fundamental_ratios
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_growth_results"
down_revision: str | Sequence[str] | None = "0008_fundamental_ratios"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "growth_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("current_period_id", sa.Uuid(), nullable=False),
        sa.Column("comparison_period_id", sa.Uuid(), nullable=True),
        sa.Column("metric_id", sa.String(length=48), nullable=False),
        sa.Column("growth_type", sa.String(length=16), nullable=False),
        sa.Column("reporting_basis", sa.String(length=16), nullable=False),
        sa.Column("current_value", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("previous_value", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("growth_pct", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("unit", sa.String(length=24), nullable=True),
        sa.Column("inputs_json", sa.JSON(), nullable=False),
        sa.Column("validation_refs_json", sa.JSON(), nullable=False),
        sa.Column("catalogue_version", sa.String(length=32), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("calculated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "reporting_basis IN ('standalone', 'consolidated')",
            name="ck_growth_results_basis",
        ),
        sa.CheckConstraint(
            "status IN ('calculated', 'insufficient_data', 'not_calculable', "
            "'not_meaningful', 'blocked_by_quality')",
            name="ck_growth_results_status",
        ),
        sa.CheckConstraint(
            "growth_type IN ('qoq', 'yoy', 'hoh', 'annual_yoy')",
            name="ck_growth_results_type",
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["comparison_period_id"], ["financial_periods.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["current_period_id"], ["financial_periods.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "current_period_id",
            "comparison_period_id",
            "metric_id",
            "growth_type",
            name="uq_growth_results_periods_metric_type",
        ),
    )
    op.create_index(
        "ix_growth_results_company_metric",
        "growth_results",
        ["company_id", "metric_id"],
        unique=False,
    )
    op.create_index(
        "ix_growth_results_current_period",
        "growth_results",
        ["current_period_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_growth_results_current_period", table_name="growth_results")
    op.drop_index("ix_growth_results_company_metric", table_name="growth_results")
    op.drop_table("growth_results")
