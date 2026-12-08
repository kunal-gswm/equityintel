"""Create ratio_results table for fundamental financial ratios.

Revision ID: 0008_fundamental_ratios
Revises: 0007_financial_validation_results
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008_fundamental_ratios"
down_revision: str | Sequence[str] | None = "0007_financial_validation_results"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ratio_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("financial_period_id", sa.Uuid(), nullable=False),
        sa.Column("ratio_id", sa.String(length=48), nullable=False),
        sa.Column("category", sa.String(length=24), nullable=False),
        sa.Column("ratio_value", sa.Numeric(precision=20, scale=6), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("calculation_method", sa.String(length=24), nullable=False),
        sa.Column("period_frequency", sa.String(length=16), nullable=False),
        sa.Column("reporting_basis", sa.String(length=16), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("unit", sa.String(length=24), nullable=False),
        sa.Column("inputs_json", sa.JSON(), nullable=False),
        sa.Column("validation_refs_json", sa.JSON(), nullable=False),
        sa.Column("catalogue_version", sa.String(length=32), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("calculated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "calculation_method IN ('flow', 'point_in_time', 'average_balance')",
            name="ck_ratio_results_method",
        ),
        sa.CheckConstraint(
            "period_frequency IN ('quarterly', 'half_yearly', 'annual')",
            name="ck_ratio_results_frequency",
        ),
        sa.CheckConstraint(
            "reporting_basis IN ('standalone', 'consolidated')",
            name="ck_ratio_results_basis",
        ),
        sa.CheckConstraint(
            "status IN ('calculated', 'insufficient_data', 'not_calculable', 'blocked_by_quality')",
            name="ck_ratio_results_status",
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["financial_period_id"], ["financial_periods.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "financial_period_id",
            "ratio_id",
            "calculation_method",
            name="uq_ratio_results_period_ratio_method",
        ),
    )
    op.create_index(
        "ix_ratio_results_company_ratio",
        "ratio_results",
        ["company_id", "ratio_id"],
        unique=False,
    )
    op.create_index(
        "ix_ratio_results_period_id", "ratio_results", ["financial_period_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_ratio_results_period_id", table_name="ratio_results")
    op.drop_index("ix_ratio_results_company_ratio", table_name="ratio_results")
    op.drop_table("ratio_results")
