"""Create valuation_runs table.

Revision ID: 0013_valuation_runs
Revises: 0012_sector_template_immutability
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013_valuation_runs"
down_revision: str | Sequence[str] | None = "0012_sector_template_immutability"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "valuation_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("security_id", sa.Uuid(), nullable=True),
        sa.Column("financial_period_id", sa.Uuid(), nullable=True),
        sa.Column("template_assignment_id", sa.Uuid(), nullable=True),
        sa.Column("template_id", sa.String(length=64), nullable=False),
        sa.Column("template_revision", sa.String(length=32), nullable=False),
        sa.Column("suitability_tier", sa.String(length=24), nullable=False),
        sa.Column("method_id", sa.String(length=32), nullable=False),
        sa.Column("formula_version", sa.String(length=32), nullable=False),
        sa.Column("valuation_date", sa.Date(), nullable=False),
        sa.Column("price_date", sa.Date(), nullable=True),
        sa.Column("period_end", sa.Date(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("adjustment_policy", sa.String(length=24), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("enterprise_value", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("equity_value", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("intrinsic_value_per_share", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("multiple_value", sa.Numeric(precision=20, scale=6), nullable=True),
        sa.Column("reported_inputs_json", sa.JSON(), nullable=False),
        sa.Column("derived_metrics_json", sa.JSON(), nullable=False),
        sa.Column("assumptions_json", sa.JSON(), nullable=False),
        sa.Column("assumption_hash", sa.String(length=64), nullable=False),
        sa.Column("outputs_json", sa.JSON(), nullable=False),
        sa.Column("sensitivity_json", sa.JSON(), nullable=True),
        sa.Column("missing_inputs_json", sa.JSON(), nullable=False),
        sa.Column("warnings_json", sa.JSON(), nullable=False),
        sa.Column("limitations_json", sa.JSON(), nullable=False),
        sa.Column("validation_refs_json", sa.JSON(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(length=120), nullable=False),
        sa.Column("calculated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "method_id IN ('pe', 'pb', 'fcff_dcf', 'residual_income')",
            name="ck_valuation_runs_method_id",
        ),
        sa.CheckConstraint(
            "suitability_tier IN ('primary', 'eligible', 'secondary', 'limited', 'unsuitable')",
            name="ck_valuation_runs_suitability_tier",
        ),
        sa.CheckConstraint(
            "status IN ('calculated', 'insufficient_data', 'blocked_by_quality', "
            "'not_calculable', 'unsuitable')",
            name="ck_valuation_runs_status",
        ),
        sa.CheckConstraint(
            "adjustment_policy IS NULL OR adjustment_policy IN "
            "('unadjusted', 'split_bonus_adjusted', 'total_return_adjusted')",
            name="ck_valuation_runs_adjustment_policy",
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["security_id"], ["securities.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["financial_period_id"], ["financial_periods.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["template_assignment_id"], ["sector_template_assignments.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_valuation_runs_company_date",
        "valuation_runs",
        ["company_id", "valuation_date"],
    )
    op.create_index(
        "ix_valuation_runs_company_method",
        "valuation_runs",
        ["company_id", "method_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_valuation_runs_company_method", table_name="valuation_runs")
    op.drop_index("ix_valuation_runs_company_date", table_name="valuation_runs")
    op.drop_table("valuation_runs")
