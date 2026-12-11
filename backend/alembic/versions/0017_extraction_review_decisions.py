"""Append-only page correction provenance.

Revision ID: 0017_extraction_review_decisions
Revises: 0016_book_cover_key
"""

from alembic import op
import sqlalchemy as sa

revision = "0017_extraction_review_decisions"
down_revision = "0016_book_cover_key"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("extraction_review_decisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("extraction_runs.id"), nullable=False),
        sa.Column("owner_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("artifact_sha256", sa.String(64), nullable=False),
        sa.Column("corrected_key", sa.Text(), nullable=False),
        sa.Column("corrected_sha256", sa.String(64), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()))
    op.create_index("ix_extraction_review_page", "extraction_review_decisions",
                    ["run_id", "page_number", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_extraction_review_page", table_name="extraction_review_decisions")
    op.drop_table("extraction_review_decisions")
