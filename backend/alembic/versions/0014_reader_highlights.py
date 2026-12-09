"""Add persisted reader highlights per user and source unit."""

from alembic import op
import sqlalchemy as sa

revision = "0014_reader_highlights"
down_revision = "0013_translation_source_version"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "reader_highlights",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("book_id", sa.String(36), sa.ForeignKey("books.id"), nullable=False),
        sa.Column("chapter_id", sa.String(36), sa.ForeignKey("chapters.id"), nullable=False),
        sa.Column("unit_id", sa.String(36), sa.ForeignKey("source_units.id"), nullable=False),
        sa.Column("owner_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("color", sa.String(24), nullable=False, server_default="blue"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("owner_id", "unit_id", name="uq_reader_highlights_owner_unit"),
    )
    op.create_index("ix_reader_highlights_book_owner", "reader_highlights", ["book_id", "owner_id"])
    op.create_index("ix_reader_highlights_chapter_id", "reader_highlights", ["chapter_id"])
    op.create_index("ix_reader_highlights_unit_id", "reader_highlights", ["unit_id"])


def downgrade():
    raise RuntimeError("Reader highlights must be preserved; use forward repair")
