"""Add provider handoff history, safe diagnostics, and owner usage reservations."""

from alembic import op
import sqlalchemy as sa

revision = "0009_translation_reliability"
down_revision = "0008_page_extraction"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_index("uq_translation_jobs_active_book_language", table_name="translation_jobs")
    op.create_index("uq_translation_jobs_active_book_language", "translation_jobs",
        ["book_id", "target_language"], unique=True,
        postgresql_where=sa.text("status IN ('queued','running','waiting_retry','paused','pause_requested','cancel_requested','awaiting_fallback_approval')"))
    op.add_column("translation_jobs", sa.Column("error_detail", sa.String(60)))
    op.add_column("translation_jobs", sa.Column("provider_policy", sa.String(24), nullable=False, server_default="pinned"))
    op.add_column("translation_jobs", sa.Column("execution_generation", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("translation_jobs", sa.Column("manual_retries", sa.Integer(), nullable=False, server_default="0"))
    for name, type_ in (("provider", sa.String(20)), ("model", sa.String(120)),
                        ("error_detail", sa.String(60)), ("estimated_input_tokens", sa.Integer()),
                        ("estimated_output_tokens", sa.Integer())):
        op.add_column("translation_attempts", sa.Column(name, type_))
    op.add_column("translation_attempts", sa.Column("execution_generation", sa.Integer(), nullable=False, server_default="0"))
    op.create_table("translation_provider_segments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("translation_jobs.id"), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False), sa.Column("model", sa.String(120), nullable=False),
        sa.Column("reason", sa.String(60), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("job_id", "generation"))
    op.create_index("ix_translation_provider_segments_job_id", "translation_provider_segments", ["job_id"])
    op.create_table("translation_fallback_proposals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("translation_jobs.id"), nullable=False),
        sa.Column("execution_generation", sa.Integer(), nullable=False),
        sa.Column("from_provider", sa.String(20), nullable=False), sa.Column("from_model", sa.String(120), nullable=False),
        sa.Column("to_provider", sa.String(20), nullable=False), sa.Column("to_model", sa.String(120), nullable=False),
        sa.Column("source_hash", sa.String(64), nullable=False), sa.Column("reason", sa.String(60), nullable=False),
        sa.Column("status", sa.String(20), nullable=False), sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("job_id", "execution_generation"))
    op.create_index("ix_translation_fallback_proposals_job_id", "translation_fallback_proposals", ["job_id"])
    op.create_table("translation_usage_accounts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("period", sa.String(7), nullable=False),
        sa.Column("requests_reserved", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens_reserved", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("cost_reserved_microusd", sa.BigInteger(), nullable=False, server_default="0"),
        sa.UniqueConstraint("owner_id", "period"))
    op.create_index("ix_translation_usage_accounts_owner_id", "translation_usage_accounts", ["owner_id"])


def downgrade():
    raise RuntimeError("Provider history and usage must be preserved; use forward repair or branch recovery")
