"""Add versioned canonical sources and durable ingestion jobs."""

from alembic import op
import sqlalchemy as sa

revision = "0006_universal_ingestion"
down_revision = "0005_refresh_attempt_scope"
branch_labels = None
depends_on = None


def upgrade():
    for name, type_ in (
        ("source_format", sa.String(12)), ("original_sha256", sa.String(64)),
        ("normalized_storage_key", sa.String(1024)), ("normalized_sha256", sa.String(64)),
        ("canonical_version", sa.String(64)), ("source_language", sa.String(40)),
        ("extraction_status", sa.String(30)),
    ):
        op.add_column("books", sa.Column(name, type_, nullable=True))
    for name, type_ in (
        ("source_byte_start", sa.BigInteger()), ("source_byte_end", sa.BigInteger()),
        ("canonical_version", sa.String(64)), ("source_locator", sa.Text()),
    ):
        op.add_column("chapters", sa.Column(name, type_, nullable=True))
    op.add_column("source_units", sa.Column("canonical_version", sa.String(64), nullable=True))
    op.add_column("source_units", sa.Column("source_locator", sa.Text(), nullable=True))
    op.create_table(
        "ingestion_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("book_id", sa.String(36), sa.ForeignKey("books.id"), nullable=False, unique=True),
        sa.Column("request_key", sa.String(120), nullable=False, unique=True),
        sa.Column("source_format", sa.String(12), nullable=False),
        sa.Column("original_sha256", sa.String(64), nullable=False),
        sa.Column("canonical_version", sa.String(64), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("stage", sa.String(30), nullable=False),
        sa.Column("desired_state", sa.String(20), nullable=False),
        sa.Column("lease_owner", sa.String(100)),
        sa.Column("lease_token", sa.String(36)),
        sa.Column("lease_generation", sa.Integer(), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("expected_sections", sa.Integer(), nullable=False),
        sa.Column("processed_sections", sa.Integer(), nullable=False),
        sa.Column("expected_chunks", sa.Integer(), nullable=False),
        sa.Column("indexed_chunks", sa.Integer(), nullable=False),
        sa.Column("extracted_characters", sa.BigInteger(), nullable=False),
        sa.Column("warning_count", sa.Integer(), nullable=False),
        sa.Column("warnings_json", sa.Text(), nullable=False),
        sa.Column("error_code", sa.String(60)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("attempts >= 0 AND max_attempts > 0 AND indexed_chunks >= 0 AND expected_chunks >= 0", name="ck_ingestion_jobs_counts"),
    )
    op.create_index("ix_ingestion_jobs_book_id", "ingestion_jobs", ["book_id"])
    op.create_index("ix_ingestion_jobs_status", "ingestion_jobs", ["status"])
    op.create_index("ix_ingestion_jobs_claim", "ingestion_jobs", ["status", "next_attempt_at", "lease_expires_at"])
    op.create_table(
        "document_blocks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("book_id", sa.String(36), sa.ForeignKey("books.id"), nullable=False),
        sa.Column("canonical_version", sa.String(64), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("source_start", sa.Integer(), nullable=False),
        sa.Column("source_end", sa.Integer(), nullable=False),
        sa.Column("source_byte_start", sa.BigInteger(), nullable=False),
        sa.Column("source_byte_end", sa.BigInteger(), nullable=False),
        sa.Column("source_hash", sa.String(64), nullable=False),
        sa.Column("locator_json", sa.Text(), nullable=False),
        sa.Column("formatting_json", sa.Text(), nullable=False),
        sa.UniqueConstraint("book_id", "canonical_version", "ordinal"),
    )
    op.create_index("ix_document_blocks_book_id", "document_blocks", ["book_id"])
    op.create_table(
        "retrieval_chunks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("book_id", sa.String(36), sa.ForeignKey("books.id"), nullable=False),
        sa.Column("canonical_version", sa.String(64), nullable=False),
        sa.Column("chapter_id", sa.String(36), sa.ForeignKey("chapters.id"), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("source_start", sa.Integer(), nullable=False),
        sa.Column("source_end", sa.Integer(), nullable=False),
        sa.Column("source_hash", sa.String(64), nullable=False),
        sa.Column("locator_json", sa.Text(), nullable=False),
        sa.UniqueConstraint("book_id", "canonical_version", "ordinal"),
    )
    op.create_index("ix_retrieval_chunks_book_id", "retrieval_chunks", ["book_id"])


def downgrade():
    raise RuntimeError("Canonical source history would be lost; use forward repair or isolated branch recovery")
