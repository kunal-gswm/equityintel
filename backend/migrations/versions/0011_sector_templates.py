"""Create sector_template_assignments table.

Revision ID: 0011_sector_templates
Revises: 0010_technical_indicators
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011_sector_templates"
down_revision: str | Sequence[str] | None = "0010_technical_indicators"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sector_template_assignments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("template_id", sa.String(length=64), nullable=False),
        sa.Column("previous_template_id", sa.String(length=64), nullable=True),
        sa.Column("template_definition_version", sa.String(length=32), nullable=False),
        sa.Column("assignment_reason", sa.Text(), nullable=False),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("assigned_by", sa.String(length=120), nullable=False),
        sa.Column("assignment_source", sa.String(length=32), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "template_id IN ('non_financial_operating_company', 'lender_nbfc')",
            name="ck_sector_template_assignments_template_id",
        ),
        sa.CheckConstraint(
            "previous_template_id IS NULL OR previous_template_id IN "
            "('non_financial_operating_company', 'lender_nbfc')",
            name="ck_sector_template_assignments_prev_template_id",
        ),
        sa.CheckConstraint(
            "assignment_source IN ('manual', 'exact_classification', 'system')",
            name="ck_sector_template_assignments_source",
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_sector_template_assignments_company_current",
        "sector_template_assignments",
        ["company_id", "is_current"],
    )
    op.create_index(
        "ix_sector_template_assignments_company_effective",
        "sector_template_assignments",
        ["company_id", "effective_date", "changed_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_sector_template_assignments_company_effective",
        table_name="sector_template_assignments",
    )
    op.drop_index(
        "ix_sector_template_assignments_company_current",
        table_name="sector_template_assignments",
    )
    op.drop_table("sector_template_assignments")
