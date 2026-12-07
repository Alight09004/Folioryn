"""Add immutable, private PDF extraction checkpoints without replacing canonical sources."""

from alembic import op
import sqlalchemy as sa

revision = "0008_page_extraction"
down_revision = "0007_private_workspace"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("extraction_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("ingestion_jobs.id"), nullable=False),
        sa.Column("book_id", sa.String(36), sa.ForeignKey("books.id"), nullable=False),
        sa.Column("owner_id", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("engine_version", sa.String(100), nullable=False),
        sa.Column("config_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("expected_pages", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("expected_pages > 0", name="ck_extraction_runs_pages_positive"))
    op.create_index("ix_extraction_runs_job_id", "extraction_runs", ["job_id"])
    op.create_index("ix_extraction_runs_book_id", "extraction_runs", ["book_id"])
    op.create_index("ix_extraction_runs_owner_id", "extraction_runs", ["owner_id"])
    op.create_table("extraction_pages",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("extraction_runs.id"), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("method", sa.String(24), nullable=False),
        sa.Column("artifact_key", sa.Text(), nullable=False),
        sa.Column("artifact_sha256", sa.String(64), nullable=False),
        sa.Column("confidence", sa.Integer()),
        sa.Column("needs_review", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("run_id", "page_number", name="uq_extraction_pages_run_page"),
        sa.CheckConstraint("page_number > 0", name="ck_extraction_pages_number_positive"),
        sa.CheckConstraint("needs_review IN (0, 1)", name="ck_extraction_pages_review_boolean"))
    op.create_index("ix_extraction_pages_run_id", "extraction_pages", ["run_id"])


def downgrade():
    raise RuntimeError("Extraction provenance must be preserved; use a forward repair")
