"""Create research_report_runs and research_report_sections tables.

Revision ID: 0016_research_reports
Revises: 0015_investor_frameworks
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016_research_reports"
down_revision: str | None = "0015_investor_frameworks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "research_report_runs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("company_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("security_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("financial_period_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("template_assignment_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("template_id", sa.String(length=64), nullable=False),
        sa.Column("template_revision", sa.String(length=24), nullable=False),
        sa.Column("as_of_date", sa.Date(), nullable=False),
        sa.Column("reporting_basis", sa.String(length=16), nullable=True),
        sa.Column("report_catalogue_version", sa.String(length=32), nullable=False),
        sa.Column("report_catalogue_revision", sa.String(length=24), nullable=False),
        sa.Column("input_snapshot_json", sa.JSON(), nullable=False),
        sa.Column("data_coverage_json", sa.JSON(), nullable=False),
        sa.Column("missing_data_json", sa.JSON(), nullable=False),
        sa.Column("limitations_json", sa.JSON(), nullable=False),
        sa.Column("methodology_json", sa.JSON(), nullable=False),
        sa.Column("disclaimer", sa.Text(), nullable=False),
        sa.Column("content_checksum", sa.String(length=64), nullable=False),
        sa.Column("created_by", sa.String(length=120), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["financial_period_id"], ["financial_periods.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["security_id"], ["securities.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["template_assignment_id"],
            ["sector_template_assignments.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_research_reports_company_date",
        "research_report_runs",
        ["company_id", "as_of_date"],
        unique=False,
    )
    op.create_index(
        "ix_research_reports_checksum",
        "research_report_runs",
        ["content_checksum"],
        unique=False,
    )

    op.create_table(
        "research_report_sections",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("report_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("section_key", sa.String(length=48), nullable=False),
        sa.Column("section_title", sa.String(length=128), nullable=False),
        sa.Column("section_order", sa.Integer(), nullable=False),
        sa.Column("coverage_status", sa.String(length=24), nullable=False),
        sa.Column("summary_text", sa.Text(), nullable=False),
        sa.Column("structured_content_json", sa.JSON(), nullable=False),
        sa.Column("claims_json", sa.JSON(), nullable=False),
        sa.Column("missing_data_json", sa.JSON(), nullable=False),
        sa.Column("limitations_json", sa.JSON(), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["report_run_id"], ["research_report_runs.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "report_run_id", "section_key", name="uq_research_report_sections_run_key"
        ),
    )
    op.create_index(
        "ix_research_report_sections_run",
        "research_report_sections",
        ["report_run_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_research_report_sections_run", table_name="research_report_sections")
    op.drop_table("research_report_sections")
    op.drop_index("ix_research_reports_checksum", table_name="research_report_runs")
    op.drop_index("ix_research_reports_company_date", table_name="research_report_runs")
    op.drop_table("research_report_runs")
