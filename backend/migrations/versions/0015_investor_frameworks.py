"""Create framework_assessment_runs and framework_criterion_results tables.

Revision ID: 0015_investor_frameworks
Revises: 0014_risk_register
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015_investor_frameworks"
down_revision: str | Sequence[str] | None = "0014_risk_register"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "framework_assessment_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("financial_period_id", sa.Uuid(), nullable=True),
        sa.Column("template_assignment_id", sa.Uuid(), nullable=True),
        sa.Column("template_id", sa.String(length=64), nullable=False),
        sa.Column("template_revision", sa.String(length=32), nullable=False),
        sa.Column("assessment_date", sa.Date(), nullable=False),
        sa.Column("catalogue_version", sa.String(length=32), nullable=False),
        sa.Column("catalogue_revision", sa.String(length=32), nullable=False),
        sa.Column("catalogue_snapshot_json", sa.JSON(), nullable=False),
        sa.Column("not_applicable_criteria_json", sa.JSON(), nullable=False),
        sa.Column("summary_json", sa.JSON(), nullable=False),
        sa.Column("limitations_json", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(length=120), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["financial_period_id"], ["financial_periods.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["template_assignment_id"], ["sector_template_assignments.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_framework_runs_company_date",
        "framework_assessment_runs",
        ["company_id", "assessment_date"],
    )

    op.create_table(
        "framework_criterion_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("assessment_run_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("framework_id", sa.String(length=48), nullable=False),
        sa.Column("criterion_id", sa.String(length=64), nullable=False),
        sa.Column("criterion_name", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("evidence_json", sa.JSON(), nullable=False),
        sa.Column("metric_values_json", sa.JSON(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=True),
        sa.Column("unit", sa.String(length=32), nullable=True),
        sa.Column("validation_refs_json", sa.JSON(), nullable=False),
        sa.Column("provenance_refs_json", sa.JSON(), nullable=False),
        sa.Column("missing_evidence_json", sa.JSON(), nullable=False),
        sa.Column("catalogue_revision", sa.String(length=32), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "framework_id IN ('buffett_inspired', 'graham_inspired', "
            "'lynch_inspired', 'dimon_inspired_risk')",
            name="ck_framework_results_framework_id",
        ),
        sa.CheckConstraint(
            "status IN ('pass', 'concern', 'fail', 'insufficient')",
            name="ck_framework_results_status",
        ),
        sa.ForeignKeyConstraint(
            ["assessment_run_id"], ["framework_assessment_runs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "assessment_run_id",
            "criterion_id",
            name="uq_framework_results_run_criterion",
        ),
    )
    op.create_index(
        "ix_framework_results_company_fw",
        "framework_criterion_results",
        ["company_id", "framework_id"],
    )
    op.create_index(
        "ix_framework_results_run_id",
        "framework_criterion_results",
        ["assessment_run_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_framework_results_run_id", table_name="framework_criterion_results")
    op.drop_index("ix_framework_results_company_fw", table_name="framework_criterion_results")
    op.drop_table("framework_criterion_results")
    op.drop_index("ix_framework_runs_company_date", table_name="framework_assessment_runs")
    op.drop_table("framework_assessment_runs")
