"""Create companies, securities, and security_symbol_history tables.

Revision ID: 0001_company_and_security_master
Revises:
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_company_and_security_master"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "companies",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("legal_name", sa.String(length=255), nullable=False),
        sa.Column("common_name", sa.String(length=255), nullable=False),
        sa.Column("cin", sa.String(length=21), nullable=True),
        sa.Column("sector", sa.String(length=120), nullable=True),
        sa.Column("industry", sa.String(length=120), nullable=True),
        sa.Column("website", sa.String(length=512), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("cin", name="uq_companies_cin"),
    )
    op.create_index("ix_companies_common_name", "companies", ["common_name"], unique=False)
    op.create_index("ix_companies_legal_name", "companies", ["legal_name"], unique=False)

    op.create_table(
        "securities",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("isin", sa.String(length=12), nullable=False),
        sa.Column("exchange", sa.String(length=10), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("bse_security_code", sa.String(length=16), nullable=True),
        sa.Column("series", sa.String(length=16), nullable=False),
        sa.Column("security_type", sa.String(length=32), nullable=False),
        sa.Column("listing_status", sa.String(length=24), nullable=False),
        sa.Column("listing_date", sa.Date(), nullable=True),
        sa.Column("delisting_date", sa.Date(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("exchange IN ('NSE', 'BSE')", name="ck_securities_exchange"),
        sa.CheckConstraint(
            "security_type IN ('EQUITY', 'PREFERENCE', 'REIT', 'INVIT', 'ETF', 'OTHER')",
            name="ck_securities_type",
        ),
        sa.CheckConstraint(
            "listing_status IN ('ACTIVE', 'SUSPENDED', 'DELISTED')",
            name="ck_securities_listing_status",
        ),
        sa.CheckConstraint(
            "(exchange != 'BSE') OR (bse_security_code IS NOT NULL AND bse_security_code != '')",
            name="ck_securities_bse_code_required",
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "exchange", "bse_security_code", name="uq_securities_exchange_bse_code"
        ),
        sa.UniqueConstraint("exchange", "isin", name="uq_securities_exchange_isin"),
        sa.UniqueConstraint(
            "exchange", "symbol", "series", name="uq_securities_exchange_symbol_series"
        ),
    )
    op.create_index("ix_securities_bse_code", "securities", ["bse_security_code"], unique=False)
    op.create_index("ix_securities_company_id", "securities", ["company_id"], unique=False)
    op.create_index("ix_securities_isin", "securities", ["isin"], unique=False)
    op.create_index("ix_securities_symbol", "securities", ["symbol"], unique=False)

    op.create_table(
        "security_symbol_history",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("security_id", sa.Uuid(), nullable=False),
        sa.Column("old_symbol", sa.String(length=32), nullable=False),
        sa.Column("new_symbol", sa.String(length=32), nullable=False),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("old_symbol != new_symbol", name="ck_symbol_history_changed"),
        sa.ForeignKeyConstraint(["security_id"], ["securities.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "security_id",
            "effective_date",
            "old_symbol",
            name="uq_symbol_history_security_effective_old",
        ),
    )
    op.create_index(
        "ix_symbol_history_old_symbol", "security_symbol_history", ["old_symbol"], unique=False
    )
    op.create_index(
        "ix_symbol_history_security_id", "security_symbol_history", ["security_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_symbol_history_security_id", table_name="security_symbol_history")
    op.drop_index("ix_symbol_history_old_symbol", table_name="security_symbol_history")
    op.drop_table("security_symbol_history")

    op.drop_index("ix_securities_symbol", table_name="securities")
    op.drop_index("ix_securities_isin", table_name="securities")
    op.drop_index("ix_securities_company_id", table_name="securities")
    op.drop_index("ix_securities_bse_code", table_name="securities")
    op.drop_table("securities")

    op.drop_index("ix_companies_legal_name", table_name="companies")
    op.drop_index("ix_companies_common_name", table_name="companies")
    op.drop_table("companies")
