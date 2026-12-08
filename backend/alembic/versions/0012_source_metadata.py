"""Optional evidence-backed embedded PDF metadata for source candidates."""

from alembic import op
import sqlalchemy as sa

revision = "0012_source_metadata"
down_revision = "0011_source_versions"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("source_versions", sa.Column("detected_title", sa.String(255)))
    op.add_column("source_versions", sa.Column("detected_author", sa.String(255)))


def downgrade():
    raise RuntimeError("Source-version metadata must be preserved; use forward repair")
