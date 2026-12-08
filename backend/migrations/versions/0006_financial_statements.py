"""Create financial_periods and financial_line_items tables.

Revision ID: 0006_financial_statements
Revises: 0005_corporate_actions
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_financial_statements"
down_revision: str | Sequence[str] | None = "0005_corporate_actions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "financial_periods",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("fiscal_year", sa.String(length=16), nullable=False),
        sa.Column("reporting_frequency", sa.String(length=16), nullable=False),
        sa.Column("reporting_basis", sa.String(length=16), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("filing_reference", sa.String(length=512), nullable=True),
        sa.Column("data_source_id", sa.Uuid(), nullable=False),
        sa.Column("retrieval_id", sa.Uuid(), nullable=False),
        sa.Column("normalized_record_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "reporting_basis IN ('standalone', 'consolidated')",
            name="ck_financial_periods_basis",
        ),
        sa.CheckConstraint("period_end >= period_start", name="ck_financial_periods_dates"),
        sa.CheckConstraint(
            "reporting_frequency IN ('quarterly', 'half_yearly', 'annual')",
            name="ck_financial_periods_frequency",
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["data_source_id"], ["data_sources.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["normalized_record_id"], ["normalized_records.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["retrieval_id"], ["source_retrievals.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "company_id",
            "period_end",
            "reporting_frequency",
            "reporting_basis",
            name="uq_financial_periods_identity",
        ),
    )
    op.create_index(
        "ix_financial_periods_company_end",
        "financial_periods",
        ["company_id", "period_end"],
        unique=False,
    )
    op.create_index(
        "ix_financial_periods_normalized_record_id",
        "financial_periods",
        ["normalized_record_id"],
        unique=False,
    )
    op.create_index(
        "ix_financial_periods_retrieval_id",
        "financial_periods",
        ["retrieval_id"],
        unique=False,
    )

    op.create_table(
        "financial_line_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("financial_period_id", sa.Uuid(), nullable=False),
        sa.Column("statement_type", sa.String(length=24), nullable=False),
        sa.Column("metric_key", sa.String(length=64), nullable=False),
        sa.Column("original_label", sa.String(length=255), nullable=False),
        sa.Column("reported_value", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("unit", sa.String(length=24), nullable=False),
        sa.Column("original_value_text", sa.String(length=64), nullable=True),
        sa.Column("original_unit", sa.String(length=64), nullable=True),
        sa.Column("data_source_id", sa.Uuid(), nullable=False),
        sa.Column("retrieval_id", sa.Uuid(), nullable=False),
        sa.Column("normalized_record_id", sa.Uuid(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "statement_type IN ('income_statement', 'balance_sheet', 'cash_flow')",
            name="ck_financial_line_items_statement_type",
        ),
        sa.CheckConstraint(
            "unit IN ('units', 'thousands', 'lakhs', 'crores', "
            "'percentage', 'per_share', 'ratio', 'other')",
            name="ck_financial_line_items_unit",
        ),
        sa.ForeignKeyConstraint(["data_source_id"], ["data_sources.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["financial_period_id"], ["financial_periods.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["normalized_record_id"], ["normalized_records.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["retrieval_id"], ["source_retrievals.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "financial_period_id",
            "statement_type",
            "metric_key",
            name="uq_financial_line_items_period_stmt_metric",
        ),
    )
    op.create_index(
        "ix_financial_line_items_metric_key", "financial_line_items", ["metric_key"], unique=False
    )
    op.create_index(
        "ix_financial_line_items_period_id",
        "financial_line_items",
        ["financial_period_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_financial_line_items_period_id", table_name="financial_line_items")
    op.drop_index("ix_financial_line_items_metric_key", table_name="financial_line_items")
    op.drop_table("financial_line_items")

    op.drop_index("ix_financial_periods_retrieval_id", table_name="financial_periods")
    op.drop_index("ix_financial_periods_normalized_record_id", table_name="financial_periods")
    op.drop_index("ix_financial_periods_company_end", table_name="financial_periods")
    op.drop_table("financial_periods")
