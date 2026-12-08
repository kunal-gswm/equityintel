"""Create validation_results table for financial data quality checks.

Revision ID: 0007_financial_validation_results
Revises: 0006_financial_statements
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_financial_validation_results"
down_revision: str | Sequence[str] | None = "0006_financial_statements"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "validation_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("financial_period_id", sa.Uuid(), nullable=True),
        sa.Column("financial_line_item_id", sa.Uuid(), nullable=True),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("rule_set_id", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("observed_json", sa.JSON(), nullable=True),
        sa.Column("expected_json", sa.JSON(), nullable=True),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "entity_type IN ('financial_period', 'company')",
            name="ck_validation_results_entity_type",
        ),
        sa.CheckConstraint(
            "severity IN ('info', 'warning', 'error')",
            name="ck_validation_results_severity",
        ),
        sa.CheckConstraint(
            "status IN ('passed', 'failed', 'insufficient_data')",
            name="ck_validation_results_status",
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["financial_line_item_id"], ["financial_line_items.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["financial_period_id"], ["financial_periods.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_validation_results_company_id", "validation_results", ["company_id"], unique=False
    )
    op.create_index(
        "ix_validation_results_entity",
        "validation_results",
        ["entity_type", "entity_id"],
        unique=False,
    )
    op.create_index(
        "ix_validation_results_period_id",
        "validation_results",
        ["financial_period_id"],
        unique=False,
    )
    op.create_index(
        "ix_validation_results_rule_id", "validation_results", ["rule_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_validation_results_rule_id", table_name="validation_results")
    op.drop_index("ix_validation_results_period_id", table_name="validation_results")
    op.drop_index("ix_validation_results_entity", table_name="validation_results")
    op.drop_index("ix_validation_results_company_id", table_name="validation_results")
    op.drop_table("validation_results")
