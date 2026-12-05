"""Add durable translation jobs, attempts, proposals and summary history."""

from alembic import op
import sqlalchemy as sa

revision = "0004_translation_jobs"
down_revision = "0003_chapter_summaries"
branch_labels = None
depends_on = None


def ident():
    return sa.Column("id", sa.String(36), primary_key=True)


def timestamp(name="created_at"):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade():
    op.create_table(
        "translation_jobs", ident(),
        sa.Column("book_id", sa.String(36), sa.ForeignKey("books.id"), nullable=False),
        sa.Column("target_language", sa.String(80), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("model", sa.String(120), nullable=False),
        sa.Column("prompt_version", sa.String(40), nullable=False),
        sa.Column("source_hash", sa.String(64), nullable=False),
        sa.Column("request_key", sa.String(120), nullable=False, unique=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("desired_state", sa.String(24), nullable=False),
        sa.Column("lease_owner", sa.String(100)),
        sa.Column("lease_token", sa.String(36)),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("lease_generation", sa.Integer, nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("max_attempts", sa.Integer, nullable=False),
        sa.Column("max_requests", sa.Integer, nullable=False),
        sa.Column("requests_used", sa.Integer, nullable=False),
        sa.Column("max_tokens", sa.BigInteger, nullable=False),
        sa.Column("tokens_used", sa.BigInteger, nullable=False),
        sa.Column("max_cost_microusd", sa.BigInteger, nullable=False),
        sa.Column("cost_used_microusd", sa.BigInteger, nullable=False),
        sa.Column("cost_rate_microusd_per_million", sa.BigInteger, nullable=False),
        sa.Column("max_batch_units", sa.Integer, nullable=False),
        sa.Column("completed_units", sa.Integer, nullable=False),
        sa.Column("total_units", sa.Integer, nullable=False),
        sa.Column("stale_units", sa.Integer, nullable=False),
        sa.Column("stale_reason", sa.String(100)),
        sa.Column("error_code", sa.String(60)), timestamp(), timestamp("updated_at"),
        sa.CheckConstraint("max_attempts > 0 AND max_requests > 0 AND max_tokens > 0 AND max_batch_units > 0", name="ck_translation_jobs_limits"),
        sa.CheckConstraint("requests_used >= 0 AND tokens_used >= 0 AND cost_used_microusd >= 0", name="ck_translation_jobs_usage"),
    )
    op.create_index("ix_translation_jobs_book_id", "translation_jobs", ["book_id"])
    op.create_index("ix_translation_jobs_claim", "translation_jobs", ["status", "next_attempt_at", "lease_expires_at"])
    op.create_index("uq_translation_jobs_active_book_language", "translation_jobs", ["book_id", "target_language"],
                    unique=True, postgresql_where=sa.text("status IN ('queued','running','waiting_retry','paused','pause_requested','cancel_requested')"))
    op.create_table(
        "translation_attempts", ident(),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("translation_jobs.id"), nullable=False),
        sa.Column("unit_ids", sa.Text, nullable=False),
        sa.Column("attempt_number", sa.Integer, nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("error_code", sa.String(60)),
        sa.Column("reserved_tokens", sa.Integer, nullable=False),
        sa.Column("actual_tokens", sa.Integer), timestamp(),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("job_id", "unit_ids", "attempt_number"),
    )
    op.create_index("ix_translation_attempts_job_id", "translation_attempts", ["job_id"])
    op.create_table(
        "translation_proposals", ident(),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("translation_jobs.id"), nullable=False),
        sa.Column("chapter_id", sa.String(36), sa.ForeignKey("chapters.id"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("payload", sa.Text, nullable=False),
        sa.Column("source_unit_ids", sa.Text, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("model", sa.String(120), nullable=False),
        sa.Column("prompt_version", sa.String(40), nullable=False),
        sa.Column("source_max_chapter", sa.Integer, nullable=False), timestamp(),
        sa.Column("sequence", sa.Integer()),
    )
    op.create_index("ix_translation_proposals_job_id", "translation_proposals", ["job_id"])
    op.create_index("ix_translation_proposals_chapter_id", "translation_proposals", ["chapter_id"])
    op.create_table(
        "chapter_summary_revisions", ident(),
        sa.Column("summary_id", sa.String(36), sa.ForeignKey("chapter_summaries.id"), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("summary", sa.Text, nullable=False),
        sa.Column("provenance", sa.String(255), nullable=False),
        sa.Column("approval", sa.String(20), nullable=False), timestamp(),
        sa.UniqueConstraint("summary_id", "version"),
    )
    op.create_index("ix_chapter_summary_revisions_summary_id", "chapter_summary_revisions", ["summary_id"])
    op.create_table(
        "translation_stale_units", ident(),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("translation_jobs.id"), nullable=False),
        sa.Column("unit_id", sa.String(36), sa.ForeignKey("source_units.id"), nullable=False),
        sa.Column("reason", sa.String(100), nullable=False), timestamp(),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("job_id", "unit_id"),
    )
    op.create_index("ix_translation_stale_units_job_id", "translation_stale_units", ["job_id"])
    op.create_index("ix_translation_stale_units_unit_id", "translation_stale_units", ["unit_id"])
    op.add_column("translation_revisions", sa.Column("job_id", sa.String(36), sa.ForeignKey("translation_jobs.id")))
    op.add_column("translation_revisions", sa.Column("input_fingerprint", sa.String(64)))
    op.create_index("ix_translation_revisions_job_id", "translation_revisions", ["job_id"])
    op.create_index("uq_translation_revisions_machine_input", "translation_revisions",
                    ["unit_id", "target_language", "input_fingerprint"], unique=True,
                    postgresql_where=sa.text("input_fingerprint IS NOT NULL"))
    op.add_column("glossary_entries", sa.Column("known_from_chapter", sa.Integer()))
    op.add_column("character_facts", sa.Column("known_from_chapter", sa.Integer()))
    op.add_column("glossary_revisions", sa.Column("known_from_chapter", sa.Integer()))
    op.add_column("character_fact_revisions", sa.Column("known_from_chapter", sa.Integer()))


def downgrade():
    raise RuntimeError("Translation job history would be lost; use a forward repair or isolated branch recovery")
