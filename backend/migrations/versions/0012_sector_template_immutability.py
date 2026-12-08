"""Add template snapshot immutability and partial unique current-assignment index.

Revision ID: 0012_sector_template_immutability
Revises: 0011_sector_templates
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012_sector_template_immutability"
down_revision: str | Sequence[str] | None = "0011_sector_templates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "sector_template_assignments",
        sa.Column(
            "template_revision",
            sa.String(length=32),
            nullable=False,
            server_default="1.0.0",
        ),
    )
    op.add_column(
        "sector_template_assignments",
        sa.Column(
            "template_snapshot_json",
            sa.JSON(),
            nullable=False,
            server_default="{}",
        ),
    )
    op.drop_index(
        "ix_sector_template_assignments_company_current",
        table_name="sector_template_assignments",
    )
    op.create_index(
        "uq_sector_template_assignments_one_current",
        "sector_template_assignments",
        ["company_id"],
        unique=True,
        sqlite_where=sa.text("is_current = 1"),
        postgresql_where=sa.text("is_current IS TRUE"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_sector_template_assignments_one_current",
        table_name="sector_template_assignments",
    )
    op.create_index(
        "ix_sector_template_assignments_company_current",
        "sector_template_assignments",
        ["company_id", "is_current"],
    )
    op.drop_column("sector_template_assignments", "template_snapshot_json")
    op.drop_column("sector_template_assignments", "template_revision")
