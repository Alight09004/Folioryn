"""Local additive-upgrade smoke; real PostgreSQL migration remains opt-in."""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def test_0006_preserves_existing_book_chapter_and_unit_rows():
    engine = sa.create_engine("sqlite://")
    metadata = sa.MetaData()
    books = sa.Table("books", metadata, sa.Column("id", sa.String(36), primary_key=True))
    chapters = sa.Table("chapters", metadata,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("book_id", sa.String(36), sa.ForeignKey("books.id")))
    units = sa.Table("source_units", metadata,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("chapter_id", sa.String(36), sa.ForeignKey("chapters.id")))
    metadata.create_all(engine)
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0006_universal_ingestion.py"
    spec = importlib.util.spec_from_file_location("d1_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == "0005_refresh_attempt_scope"
    with engine.begin() as connection:
        connection.execute(books.insert().values(id="legacy-book"))
        connection.execute(chapters.insert().values(id="legacy-chapter", book_id="legacy-book"))
        connection.execute(units.insert().values(id="legacy-unit", chapter_id="legacy-chapter"))
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            migration.upgrade()
    with engine.connect() as connection:
        inspector = sa.inspect(connection)
        assert {"ingestion_jobs", "document_blocks", "retrieval_chunks"}.issubset(
            set(inspector.get_table_names()))
        assert {"normalized_storage_key", "canonical_version", "original_sha256"}.issubset(
            {column["name"] for column in inspector.get_columns("books")})
        assert connection.execute(sa.select(books.c.id)).scalar() == "legacy-book"
        assert connection.execute(sa.select(chapters.c.id)).scalar() == "legacy-chapter"
        assert connection.execute(sa.select(units.c.id)).scalar() == "legacy-unit"
    engine.dispose()
