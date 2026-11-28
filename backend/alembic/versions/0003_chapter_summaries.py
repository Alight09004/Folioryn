from alembic import op
import sqlalchemy as sa

revision = "0003_chapter_summaries"
down_revision = "0002_translation_foundation"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chapter_summaries",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("chapter_id", sa.String(36), sa.ForeignKey("chapters.id"), nullable=False),
        sa.Column("target_language", sa.String(80), nullable=False),
        sa.Column("summary", sa.Text, nullable=False),
        sa.Column("approval", sa.String(20), nullable=False),
        sa.Column("provenance", sa.String(255), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("chapter_id", "target_language"),
    )
    op.create_index("ix_chapter_summaries_chapter_id", "chapter_summaries", ["chapter_id"])


def downgrade():
    raise RuntimeError("Chapter summaries would be lost; use a forward repair or isolated branch recovery")
