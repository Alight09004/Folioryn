"""Preserve historical canonical structure alongside reviewable candidates."""

from alembic import op
import sqlalchemy as sa

revision = "0011_source_versions"
down_revision = "0010_translation_style"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("chapters", sa.Column("document_role", sa.String(30), nullable=False, server_default="main"))
    op.add_column("chapters", sa.Column("structure_confidence", sa.String(20), nullable=False, server_default="unverified"))
    op.add_column("chapters", sa.Column("translate_default", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("source_units", sa.Column("document_role", sa.String(30), nullable=False, server_default="main"))
    op.add_column("source_units", sa.Column("translate_default", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.drop_constraint("chapters_book_id_ordinal_key", "chapters", type_="unique")
    op.create_unique_constraint("uq_chapters_book_version_ordinal", "chapters",
                                ["book_id", "canonical_version", "ordinal"])
    op.create_table("source_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("book_id", sa.String(36), sa.ForeignKey("books.id"), nullable=False),
        sa.Column("owner_id", sa.String(36), sa.ForeignKey("users.id")),
        sa.Column("canonical_version", sa.String(64), nullable=False),
        sa.Column("original_sha256", sa.String(64), nullable=False),
        sa.Column("normalized_sha256", sa.String(64), nullable=False),
        sa.Column("normalized_storage_key", sa.String(1024), nullable=False),
        sa.Column("source_language", sa.String(40)),
        sa.Column("manifest_storage_key", sa.String(1024)),
        sa.Column("structure_version", sa.String(60), nullable=False),
        sa.Column("settings_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("chapter_count", sa.Integer(), nullable=False),
        sa.Column("unit_count", sa.Integer(), nullable=False),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("warnings_json", sa.Text(), nullable=False),
        sa.Column("comparison_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("book_id", "canonical_version"))
    op.create_index("ix_source_versions_book_id", "source_versions", ["book_id"])
    op.create_index("ix_source_versions_owner_id", "source_versions", ["owner_id"])
    op.create_table("source_reprocess_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("book_id", sa.String(36), sa.ForeignKey("books.id"), nullable=False),
        sa.Column("owner_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("original_sha256", sa.String(64), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("stage", sa.String(24), nullable=False),
        sa.Column("lease_token", sa.String(36)),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("cancel_requested", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("version_id", sa.String(36), sa.ForeignKey("source_versions.id")),
        sa.Column("error_code", sa.String(60)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index("ix_source_reprocess_jobs_book_id", "source_reprocess_jobs", ["book_id"])
    op.create_index("ix_source_reprocess_jobs_owner_id", "source_reprocess_jobs", ["owner_id"])
    op.create_index("ix_source_reprocess_claim", "source_reprocess_jobs", ["status", "lease_expires_at"])
    # Historical rows remain untouched. Their active artifact is registered
    # without rewriting chapter IDs, source bytes, vectors, or translations.
    op.execute("""INSERT INTO source_versions
        (id, book_id, owner_id, canonical_version, original_sha256,
         normalized_sha256, normalized_storage_key, source_language,
         manifest_storage_key,
         structure_version, settings_hash, status, chapter_count, unit_count,
         chunk_count, warnings_json, comparison_json)
        SELECT gen_random_uuid()::text, b.id, b.owner_id, b.canonical_version,
               b.original_sha256, b.normalized_sha256, b.normalized_storage_key,
               b.source_language,
               NULL, 'legacy', repeat('0', 64), 'active',
               (SELECT count(*) FROM chapters c WHERE c.book_id = b.id),
               (SELECT count(*) FROM source_units u JOIN chapters c ON c.id = u.chapter_id WHERE c.book_id = b.id),
               (SELECT count(*) FROM retrieval_chunks r WHERE r.book_id = b.id AND r.canonical_version = b.canonical_version),
               '[]', '{}'
          FROM books b WHERE b.canonical_version IS NOT NULL
            AND b.original_sha256 IS NOT NULL AND b.normalized_sha256 IS NOT NULL
            AND b.normalized_storage_key IS NOT NULL""")


def downgrade():
    raise RuntimeError("Source-version history must be preserved; use forward repair")
