"""Optional book-job style context without changing historical translations."""

from alembic import op
import sqlalchemy as sa

revision = "0010_translation_style"
down_revision = "0009_translation_reliability"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("translation_jobs", sa.Column("style_instructions", sa.String(500),
        nullable=False, server_default=""))


def downgrade():
    raise RuntimeError("Style context history must be preserved; use forward repair")
