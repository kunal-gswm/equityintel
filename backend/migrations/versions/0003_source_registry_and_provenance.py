"""Create data_sources, source_retrievals, raw_payloads, and normalized_records tables.

Revision ID: 0003_source_registry_and_provenance
Revises: 0002_security_master_integrity
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_source_registry_and_provenance"
down_revision: str | Sequence[str] | None = "0002_security_master_integrity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "data_sources",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider_name", sa.String(length=120), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("reference_url", sa.String(length=512), nullable=True),
        sa.Column("licensing_status", sa.String(length=24), nullable=False),
        sa.Column("terms_reference", sa.String(length=512), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("expected_freshness_hours", sa.Integer(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "expected_freshness_hours IS NULL OR expected_freshness_hours > 0",
            name="ck_data_sources_freshness_hours",
        ),
        sa.CheckConstraint(
            "licensing_status IN ('permitted', 'restricted', 'prohibited', 'unknown')",
            name="ck_data_sources_licensing_status",
        ),
        sa.CheckConstraint(
            "source_type IN ('EXCHANGE_FILING', 'MARKET_DATA', 'CORPORATE_ACTION', "
            "'REFERENCE_MASTER', 'MACRO_OFFICIAL', 'NEWS', 'OTHER')",
            name="ck_data_sources_type",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider_name", name="uq_data_sources_provider_name"),
    )
    op.create_index(
        "ix_data_sources_licensing_status", "data_sources", ["licensing_status"], unique=False
    )

    op.create_table(
        "source_retrievals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("data_source_id", sa.Uuid(), nullable=False),
        sa.Column("security_id", sa.Uuid(), nullable=True),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retrieval_status", sa.String(length=24), nullable=False),
        sa.Column("source_reference", sa.String(length=512), nullable=True),
        sa.Column("payload_checksum", sa.String(length=64), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(retrieval_status != 'failed') OR "
            "(error_detail IS NOT NULL AND error_detail != '')",
            name="ck_source_retrievals_failed_error",
        ),
        sa.CheckConstraint(
            "retrieval_status IN ('succeeded', 'failed', 'partial')",
            name="ck_source_retrievals_status",
        ),
        sa.ForeignKeyConstraint(["data_source_id"], ["data_sources.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["security_id"], ["securities.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_source_retrievals_data_source_id",
        "source_retrievals",
        ["data_source_id"],
        unique=False,
    )
    op.create_index(
        "ix_source_retrievals_retrieved_at", "source_retrievals", ["retrieved_at"], unique=False
    )
    op.create_index(
        "ix_source_retrievals_security_id", "source_retrievals", ["security_id"], unique=False
    )
    op.create_index(
        "ix_source_retrievals_status", "source_retrievals", ["retrieval_status"], unique=False
    )

    op.create_table(
        "raw_payloads",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("retrieval_id", sa.Uuid(), nullable=False),
        sa.Column("content_type", sa.String(length=120), nullable=False),
        sa.Column("raw_content", sa.Text(), nullable=False),
        sa.Column("payload_checksum", sa.String(length=64), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("byte_size >= 0", name="ck_raw_payloads_byte_size"),
        sa.ForeignKeyConstraint(["retrieval_id"], ["source_retrievals.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("retrieval_id", name="uq_raw_payloads_retrieval_id"),
    )
    op.create_index("ix_raw_payloads_checksum", "raw_payloads", ["payload_checksum"], unique=False)

    op.create_table(
        "normalized_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("data_source_id", sa.Uuid(), nullable=False),
        sa.Column("retrieval_id", sa.Uuid(), nullable=False),
        sa.Column("raw_payload_id", sa.Uuid(), nullable=False),
        sa.Column("security_id", sa.Uuid(), nullable=True),
        sa.Column("record_domain", sa.String(length=40), nullable=False),
        sa.Column("transformation_id", sa.String(length=64), nullable=False),
        sa.Column("transformed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("normalization_status", sa.String(length=24), nullable=False),
        sa.Column("normalized_data_json", sa.JSON(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "normalization_status IN ('normalized', 'partial', 'failed', 'stale')",
            name="ck_normalized_records_status",
        ),
        sa.ForeignKeyConstraint(["data_source_id"], ["data_sources.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["raw_payload_id"], ["raw_payloads.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["retrieval_id"], ["source_retrievals.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["security_id"], ["securities.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_normalized_records_data_source_id",
        "normalized_records",
        ["data_source_id"],
        unique=False,
    )
    op.create_index(
        "ix_normalized_records_domain", "normalized_records", ["record_domain"], unique=False
    )
    op.create_index(
        "ix_normalized_records_raw_payload_id",
        "normalized_records",
        ["raw_payload_id"],
        unique=False,
    )
    op.create_index(
        "ix_normalized_records_retrieval_id",
        "normalized_records",
        ["retrieval_id"],
        unique=False,
    )
    op.create_index(
        "ix_normalized_records_security_id",
        "normalized_records",
        ["security_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_normalized_records_security_id", table_name="normalized_records")
    op.drop_index("ix_normalized_records_retrieval_id", table_name="normalized_records")
    op.drop_index("ix_normalized_records_raw_payload_id", table_name="normalized_records")
    op.drop_index("ix_normalized_records_domain", table_name="normalized_records")
    op.drop_index("ix_normalized_records_data_source_id", table_name="normalized_records")
    op.drop_table("normalized_records")

    op.drop_index("ix_raw_payloads_checksum", table_name="raw_payloads")
    op.drop_table("raw_payloads")

    op.drop_index("ix_source_retrievals_status", table_name="source_retrievals")
    op.drop_index("ix_source_retrievals_security_id", table_name="source_retrievals")
    op.drop_index("ix_source_retrievals_retrieved_at", table_name="source_retrievals")
    op.drop_index("ix_source_retrievals_data_source_id", table_name="source_retrievals")
    op.drop_table("source_retrievals")

    op.drop_index("ix_data_sources_licensing_status", table_name="data_sources")
    op.drop_table("data_sources")
