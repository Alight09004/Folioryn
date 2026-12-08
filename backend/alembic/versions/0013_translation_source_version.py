"""Pin translation jobs to their canonical structure version.

Identical normalized text may have different chapter boundaries. A text hash
alone cannot fence an old worker after a structure-only source switch.
"""

from alembic import op
import sqlalchemy as sa


revision = "0013_translation_source_version"
down_revision = "0012_source_metadata"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("translation_jobs", sa.Column("source_version", sa.String(64)))
    op.create_index("ix_translation_jobs_source_version", "translation_jobs", ["source_version"])
    # Backfill only when the normalized hash identifies exactly one version.
    # Ambiguous historic jobs remain nullable and are fenced for manual review.
    op.execute("""
        UPDATE translation_jobs AS job
        SET source_version = (
            SELECT MIN(version.canonical_version)
            FROM source_versions AS version
            WHERE version.book_id = job.book_id
              AND version.normalized_sha256 = job.source_hash
            HAVING COUNT(*) = 1
        )
        WHERE EXISTS (
            SELECT 1 FROM source_versions AS version
            WHERE version.book_id = job.book_id
              AND version.normalized_sha256 = job.source_hash
        )
    """)
    op.execute("""
        UPDATE translation_jobs AS job
        SET source_version = book.canonical_version
        FROM books AS book
        WHERE job.book_id = book.id
          AND job.source_version IS NULL
          AND book.normalized_storage_key IS NULL
          AND book.canonical_version IS NOT NULL
          AND (book.normalized_sha256 IS NULL OR book.normalized_sha256 = job.source_hash)
    """)


def downgrade():
    raise RuntimeError("Job source provenance must be preserved; use forward repair")
