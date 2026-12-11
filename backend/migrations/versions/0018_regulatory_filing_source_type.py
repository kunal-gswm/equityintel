"""Add REGULATORY_FILING to data_sources source_type check constraint.

Revision ID: 0018_regulatory_filing_source_type
Revises: 0017_reproducibility_manifest
Create Date: 2026-12-11
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0018_regulatory_filing_source_type"
down_revision: str | None = "0017_reproducibility_manifest"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("data_sources") as batch_op:
        batch_op.drop_constraint("ck_data_sources_type", type_="check")
        batch_op.create_check_constraint(
            "ck_data_sources_type",
            "source_type IN ('EXCHANGE_FILING', 'REGULATORY_FILING', 'MARKET_DATA', "
            "'CORPORATE_ACTION', 'REFERENCE_MASTER', 'MACRO_OFFICIAL', 'NEWS', 'OTHER')",
        )


def downgrade() -> None:
    with op.batch_alter_table("data_sources") as batch_op:
        batch_op.drop_constraint("ck_data_sources_type", type_="check")
        batch_op.create_check_constraint(
            "ck_data_sources_type",
            "source_type IN ('EXCHANGE_FILING', 'MARKET_DATA', 'CORPORATE_ACTION', "
            "'REFERENCE_MASTER', 'MACRO_OFFICIAL', 'NEWS', 'OTHER')",
        )
