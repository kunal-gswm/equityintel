"""Create risk_assessment_runs and risk_register_entries tables.

Revision ID: 0014_risk_register
Revises: 0013_valuation_runs
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014_risk_register"
down_revision: str | Sequence[str] | None = "0013_valuation_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "risk_assessment_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("security_id", sa.Uuid(), nullable=True),
        sa.Column("financial_period_id", sa.Uuid(), nullable=True),
        sa.Column("template_assignment_id", sa.Uuid(), nullable=True),
        sa.Column("template_id", sa.String(length=64), nullable=False),
        sa.Column("template_revision", sa.String(length=32), nullable=False),
        sa.Column("assessment_date", sa.Date(), nullable=False),
        sa.Column("rule_set_id", sa.String(length=64), nullable=False),
        sa.Column("assumptions_json", sa.JSON(), nullable=False),
        sa.Column("assumption_hash", sa.String(length=64), nullable=False),
        sa.Column("stress_results_json", sa.JSON(), nullable=False),
        sa.Column("validation_refs_json", sa.JSON(), nullable=False),
        sa.Column("summary_json", sa.JSON(), nullable=False),
        sa.Column("limitations_json", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(length=120), nullable=False),
        sa.Column("assessed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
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
        "ix_risk_assessment_runs_company_date",
        "risk_assessment_runs",
        ["company_id", "assessment_date"],
    )

    op.create_table(
        "risk_register_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("assessment_run_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("category", sa.String(length=24), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("sector_applicability", sa.String(length=64), nullable=False),
        sa.Column("assessment_status", sa.String(length=24), nullable=False),
        sa.Column("likelihood", sa.String(length=16), nullable=False),
        sa.Column("impact", sa.String(length=16), nullable=False),
        sa.Column("evidence_json", sa.JSON(), nullable=False),
        sa.Column("evidence_period_end", sa.Date(), nullable=True),
        sa.Column("evidence_price_date", sa.Date(), nullable=True),
        sa.Column("provenance_refs_json", sa.JSON(), nullable=False),
        sa.Column("monitoring_indicators_json", sa.JSON(), nullable=False),
        sa.Column("trigger_conditions", sa.Text(), nullable=False),
        sa.Column("stress_assumptions_json", sa.JSON(), nullable=False),
        sa.Column("missing_evidence_json", sa.JSON(), nullable=False),
        sa.Column("rule_set_id", sa.String(length=64), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("assessed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "category IN ('financial', 'business', 'market', 'governance', "
            "'liquidity', 'credit', 'macro')",
            name="ck_risk_entries_category",
        ),
        sa.CheckConstraint(
            "assessment_status IN ('assessed', 'missing_evidence', "
            "'not_applicable', 'unable_to_assess')",
            name="ck_risk_entries_status",
        ),
        sa.CheckConstraint(
            "likelihood IN ('low', 'medium', 'high', 'unknown')",
            name="ck_risk_entries_likelihood",
        ),
        sa.CheckConstraint(
            "impact IN ('low', 'medium', 'high', 'unknown')",
            name="ck_risk_entries_impact",
        ),
        sa.ForeignKeyConstraint(
            ["assessment_run_id"], ["risk_assessment_runs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "assessment_run_id",
            "rule_id",
            name="uq_risk_entries_run_rule",
        ),
    )
    op.create_index(
        "ix_risk_entries_company_cat",
        "risk_register_entries",
        ["company_id", "category"],
    )
    op.create_index(
        "ix_risk_entries_run_id",
        "risk_register_entries",
        ["assessment_run_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_risk_entries_run_id", table_name="risk_register_entries")
    op.drop_index("ix_risk_entries_company_cat", table_name="risk_register_entries")
    op.drop_table("risk_register_entries")
    op.drop_index("ix_risk_assessment_runs_company_date", table_name="risk_assessment_runs")
    op.drop_table("risk_assessment_runs")
