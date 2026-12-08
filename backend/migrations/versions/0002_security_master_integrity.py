"""Add isin_issuers and security date/exchange check constraints.

Revision ID: 0002_security_master_integrity
Revises: 0001_company_and_security_master
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_security_master_integrity"
down_revision: str | Sequence[str] | None = "0001_company_and_security_master"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "isin_issuers",
        sa.Column("isin", sa.String(length=12), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("isin"),
        sa.UniqueConstraint("isin", "company_id", name="uq_isin_issuers_isin_company"),
    )
    op.create_index("ix_isin_issuers_company_id", "isin_issuers", ["company_id"], unique=False)

    # Backfill existing securities into isin_issuers before adding the composite FK.
    op.execute(
        "INSERT INTO isin_issuers (isin, company_id) "
        "SELECT isin, MIN(company_id) FROM securities GROUP BY isin"
    )

    with op.batch_alter_table("securities") as batch_op:
        batch_op.create_foreign_key(
            "fk_securities_isin_company",
            "isin_issuers",
            ["isin", "company_id"],
            ["isin", "company_id"],
            ondelete="RESTRICT",
        )
        batch_op.create_check_constraint(
            "ck_securities_nse_no_bse_code",
            "(exchange != 'NSE') OR (bse_security_code IS NULL)",
        )
        batch_op.create_check_constraint(
            "ck_securities_delisting_after_listing",
            "(delisting_date IS NULL) OR (listing_date IS NULL) "
            "OR (delisting_date >= listing_date)",
        )


def downgrade() -> None:
    with op.batch_alter_table("securities") as batch_op:
        batch_op.drop_constraint("ck_securities_delisting_after_listing", type_="check")
        batch_op.drop_constraint("ck_securities_nse_no_bse_code", type_="check")
        batch_op.drop_constraint("fk_securities_isin_company", type_="foreignkey")

    op.drop_index("ix_isin_issuers_company_id", table_name="isin_issuers")
    op.drop_table("isin_issuers")
