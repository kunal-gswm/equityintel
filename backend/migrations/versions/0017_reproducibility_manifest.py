"""Add reproducibility manifest, hash, and scenario lineage to research_report_runs.

Revision ID: 0017_reproducibility_manifest
Revises: 0016_research_reports
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017_reproducibility_manifest"
down_revision: str | None = "0016_research_reports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("research_report_runs") as batch_op:
        batch_op.add_column(
            sa.Column("parent_run_id", sa.Uuid(as_uuid=True), nullable=True)
        )
        batch_op.add_column(
            sa.Column("scenario_label", sa.String(length=120), nullable=True)
        )
        batch_op.add_column(
            sa.Column("reproducibility_hash", sa.String(length=64), nullable=True)
        )
        batch_op.add_column(
            sa.Column("reproducibility_manifest_json", sa.JSON(), nullable=True)
        )
        batch_op.create_foreign_key(
            "fk_research_report_runs_parent_run_id",
            "research_report_runs",
            ["parent_run_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        batch_op.create_index(
            "ix_research_reports_repro_hash",
            ["reproducibility_hash"],
            unique=False,
        )
        batch_op.create_index(
            "ix_research_reports_parent_run",
            ["parent_run_id"],
            unique=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("research_report_runs") as batch_op:
        batch_op.drop_index("ix_research_reports_parent_run")
        batch_op.drop_index("ix_research_reports_repro_hash")
        batch_op.drop_constraint(
            "fk_research_report_runs_parent_run_id",
            type_="foreignkey",
        )
        batch_op.drop_column("reproducibility_manifest_json")
        batch_op.drop_column("reproducibility_hash")
        batch_op.drop_column("scenario_label")
        batch_op.drop_column("parent_run_id")
