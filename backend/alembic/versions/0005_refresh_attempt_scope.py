"""Scope retries to an explicit stale-memory refresh generation."""

from alembic import op
import sqlalchemy as sa

revision = "0005_refresh_attempt_scope"
down_revision = "0004_translation_jobs"
branch_labels = None
depends_on = None


def upgrade():
    # Existing jobs/attempts start in generation zero. Server defaults allow
    # additive NOT NULL columns without rewriting or discarding old rows.
    op.add_column("translation_jobs", sa.Column("refresh_generation", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("translation_attempts", sa.Column("refresh_generation", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("translation_attempts", sa.Column("retry_count", sa.Integer(), nullable=False, server_default="1"))


def downgrade():
    raise RuntimeError("Retry history would be lost; use a forward repair or isolated branch recovery")
