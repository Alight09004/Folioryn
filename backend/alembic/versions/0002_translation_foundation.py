from alembic import op
import sqlalchemy as sa

revision = "0002_translation_foundation"
down_revision = "0001_reconcile_books"
branch_labels = None
depends_on = None


def _id():
    return sa.Column("id", sa.String(36), primary_key=True)


def _book():
    return sa.Column("book_id", sa.String(36), sa.ForeignKey("books.id"), nullable=False)


def _time(name="created_at"):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def _index(table, *names):
    for name in names:
        op.create_index(f"ix_{table}_{name}", table, [name])


def upgrade():
    op.create_table("chapters", _id(), _book(), sa.Column("ordinal", sa.Integer, nullable=False),
                    sa.Column("title", sa.String(255), nullable=False),
                    sa.Column("source_start", sa.Integer, nullable=False), sa.Column("source_end", sa.Integer, nullable=False),
                    sa.Column("source_hash", sa.String(64), nullable=False), _time(),
                    sa.UniqueConstraint("book_id", "ordinal"))
    _index("chapters", "book_id")
    op.create_table("source_units", _id(), sa.Column("chapter_id", sa.String(36), sa.ForeignKey("chapters.id"), nullable=False),
                    sa.Column("ordinal", sa.Integer, nullable=False), sa.Column("source_start", sa.Integer, nullable=False),
                    sa.Column("source_end", sa.Integer, nullable=False), sa.Column("source_hash", sa.String(64), nullable=False),
                    sa.UniqueConstraint("chapter_id", "ordinal"))
    _index("source_units", "chapter_id")
    op.create_table("translation_runs", _id(), sa.Column("chapter_id", sa.String(36), sa.ForeignKey("chapters.id"), nullable=False),
                    sa.Column("target_language", sa.String(80), nullable=False), sa.Column("provider", sa.String(20), nullable=False),
                    sa.Column("model", sa.String(120), nullable=False), sa.Column("status", sa.String(20), nullable=False),
                    sa.Column("error_code", sa.String(40)), _time(), _time("updated_at"),
                    sa.UniqueConstraint("chapter_id", "target_language"))
    _index("translation_runs", "chapter_id")
    op.create_table("translation_revisions", _id(),
                    sa.Column("unit_id", sa.String(36), sa.ForeignKey("source_units.id"), nullable=False),
                    sa.Column("run_id", sa.String(36), sa.ForeignKey("translation_runs.id"), nullable=False),
                    sa.Column("target_language", sa.String(80), nullable=False), sa.Column("revision", sa.Integer, nullable=False),
                    sa.Column("translated_text", sa.Text, nullable=False), sa.Column("source_hash", sa.String(64), nullable=False),
                    sa.Column("memory_snapshot", sa.Text, nullable=False), sa.Column("provider", sa.String(20), nullable=False),
                    sa.Column("model", sa.String(120), nullable=False), sa.Column("status", sa.String(20), nullable=False), _time(),
                    sa.UniqueConstraint("unit_id", "target_language", "revision"))
    _index("translation_revisions", "unit_id")
    op.create_table("glossary_entries", _id(), _book(), sa.Column("source_term", sa.String(255), nullable=False),
                    sa.Column("target_language", sa.String(80), nullable=False), sa.Column("translation", sa.String(255), nullable=False),
                    sa.Column("locked", sa.Boolean, nullable=False), sa.Column("approval", sa.String(20), nullable=False),
                    sa.Column("provenance", sa.String(255), nullable=False), sa.Column("version", sa.Integer, nullable=False),
                    _time("updated_at"), sa.UniqueConstraint("book_id", "source_term", "target_language"))
    _index("glossary_entries", "book_id")
    op.create_table("glossary_revisions", _id(), sa.Column("entry_id", sa.String(36), sa.ForeignKey("glossary_entries.id"), nullable=False),
                    sa.Column("version", sa.Integer, nullable=False), sa.Column("translation", sa.String(255), nullable=False),
                    sa.Column("locked", sa.Boolean, nullable=False), sa.Column("approval", sa.String(20), nullable=False),
                    sa.Column("provenance", sa.String(255), nullable=False), _time(), sa.UniqueConstraint("entry_id", "version"))
    _index("glossary_revisions", "entry_id")
    op.create_table("character_facts", _id(), _book(), sa.Column("character_name", sa.String(255), nullable=False),
                    sa.Column("fact_kind", sa.String(30), nullable=False), sa.Column("fact_key", sa.String(255), nullable=False),
                    sa.Column("fact_value", sa.String(500), nullable=False), sa.Column("valid_from", sa.Integer, nullable=False),
                    sa.Column("valid_until", sa.Integer), sa.Column("approval", sa.String(20), nullable=False),
                    sa.Column("provenance", sa.String(255), nullable=False), sa.Column("version", sa.Integer, nullable=False),
                    _time("updated_at"), sa.UniqueConstraint("book_id", "character_name", "fact_kind", "fact_key", "valid_from"))
    _index("character_facts", "book_id")
    op.create_table("character_fact_revisions", _id(),
                    sa.Column("fact_id", sa.String(36), sa.ForeignKey("character_facts.id"), nullable=False),
                    sa.Column("version", sa.Integer, nullable=False), sa.Column("fact_value", sa.String(500), nullable=False),
                    sa.Column("valid_until", sa.Integer), sa.Column("approval", sa.String(20), nullable=False),
                    sa.Column("provenance", sa.String(255), nullable=False), _time(), sa.UniqueConstraint("fact_id", "version"))
    _index("character_fact_revisions", "fact_id")


def downgrade():
    raise RuntimeError("Translation data would be lost; use a forward repair or isolated branch recovery")
