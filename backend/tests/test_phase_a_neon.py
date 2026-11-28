import hashlib
import io
import os
import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.autogenerate import compare_metadata
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.core.database import Base, get_db
from app.main import app
from app.models.book import Book
from app.services import retrieval, storage as r2


BACKEND_DIR = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(
    not os.getenv("PHASE_A_BRANCH_URL"),
    reason="Requires an explicitly selected isolated Neon test branch",
)


def branch_url():
    raw = os.environ["PHASE_A_BRANCH_URL"]
    expected = os.environ["PHASE_A_EXPECTED_ENDPOINT"]
    assert os.environ["PHASE_A_TEST_BRANCH_ID"].startswith("br-")
    url = make_url(raw)
    assert (url.host or "").startswith(expected + ".")
    assert "-pooler" not in (url.host or "")
    return url


def engine_for(url):
    return create_engine(url.set(drivername="postgresql+psycopg"), connect_args={"connect_timeout": 10})


def migration_config():
    return Config(str(BACKEND_DIR / "alembic.ini"))


def upgrade(url, monkeypatch):
    monkeypatch.setenv("MIGRATION_DATABASE_URL", url.render_as_string(hide_password=False))
    monkeypatch.setenv("MIGRATION_EXPECTED_ENDPOINT", os.environ["PHASE_A_EXPECTED_ENDPOINT"])
    command.upgrade(migration_config(), "head")


def make_test_database(url, prefix):
    name = f"{prefix}_{uuid.uuid4().hex[:16]}"
    admin = engine_for(url)
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
    finally:
        admin.dispose()
    return url.set(database=name)


def test_01_legacy_upgrade_and_repeat(monkeypatch):
    url = branch_url()
    engine = engine_for(url)
    try:
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM public.books")) == 0
            assert "size_bytes" not in {c["name"] for c in inspect(conn).get_columns("books")}
        upgrade(url, monkeypatch)
        with engine.connect() as conn:
            inspector = inspect(conn)
            assert {c["name"] for c in inspector.get_columns("books")} == set(Book.__table__.columns.keys())
            assert {i["name"] for i in inspector.get_indexes("books")} >= {"ix_books_filename", "ix_books_status"}
            assert {c["name"] for c in inspector.get_check_constraints("books")} == {
                "ck_books_size_bytes", "ck_books_character_count", "ck_books_chunk_count", "ck_books_chapter_count",
            }
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0001_reconcile_books"
            assert compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True, "compare_server_default": True}), Base.metadata) == []
        upgrade(url, monkeypatch)
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0001_reconcile_books"
            assert conn.scalar(text("SELECT count(*) FROM books")) == 0
    finally:
        engine.dispose()


def test_02_book_reads_inserts_and_storage(monkeypatch, tmp_path):
    url = branch_url()
    engine = engine_for(url)
    factory = sessionmaker(engine, expire_on_commit=False)
    db_id = str(uuid.uuid4())
    upload_id = None
    uploaded_key = None
    qdrant = QdrantClient(path=str(tmp_path / "qdrant"))
    monkeypatch.setattr(retrieval, "_qdrant_client", qdrant)
    monkeypatch.setattr(retrieval, "embed_texts", lambda texts: [[1.0] + [0.0] * 383 for _ in texts])

    def branch_db():
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = branch_db
    client = TestClient(app)
    try:
        with factory() as session:
            session.add(Book(id=db_id, filename="phase-a-read-test.txt", status="ready"))
            session.commit()
            assert session.get(Book, db_id).filename == "phase-a-read-test.txt"

        assert client.get(f"/storage/books/{db_id}").status_code == 200
        assert any(item["id"] == db_id for item in client.get("/storage/books").json())

        if not all((r2.R2_BUCKET, r2.R2_ENDPOINT, r2.R2_ACCESS_KEY_ID, r2.R2_SECRET_ACCESS_KEY)):
            pytest.skip("R2 test credentials are not configured")

        filename = f"phase-a-{uuid.uuid4().hex}.txt"
        content = b"Chapter 1\nPhase A isolated migration and storage test."
        response = client.post("/storage/upload", files={"file": (filename, io.BytesIO(content), "text/plain")})
        assert response.status_code == 201, response.text
        payload = response.json()
        upload_id = payload["book"]["id"]
        uploaded_key = payload["book"]["storage_key"]
        assert payload["book"]["status"] == "ready"
        assert uploaded_key == f"books/{upload_id}/original.txt"
        assert payload["indexing"]["book_id"] == upload_id
        assert hashlib.sha256(r2.download_file(uploaded_key)).digest() == hashlib.sha256(content).digest()
        points, _ = qdrant.scroll(retrieval.COLLECTION, with_payload=True)
        assert points and {point.payload["book_id"] for point in points} == {upload_id}
        assert client.get(f"/storage/books/{upload_id}").json()["id"] == upload_id
        assert any(item["id"] == upload_id for item in client.get("/storage/books").json())
    finally:
        app.dependency_overrides.clear()
        if uploaded_key:
            r2.delete_file(uploaded_key)
        with factory() as session:
            for book_id in (db_id, upload_id):
                if book_id:
                    book = session.get(Book, book_id)
                    if book:
                        session.delete(book)
            session.commit()
        qdrant.close()
        engine.dispose()


def test_03_fresh_database_creation(monkeypatch):
    url = make_test_database(branch_url(), "phase_a_fresh")
    upgrade(url, monkeypatch)
    engine = engine_for(url)
    try:
        with engine.connect() as conn:
            assert {c["name"] for c in inspect(conn).get_columns("books")} == set(Book.__table__.columns.keys())
            assert compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True, "compare_server_default": True}), Base.metadata) == []
    finally:
        engine.dispose()


def test_04_failed_upgrade_rolls_back(monkeypatch):
    url = make_test_database(branch_url(), "phase_a_rollback")
    engine = engine_for(url)
    try:
        with engine.begin() as conn:
            conn.execute(text("""CREATE TABLE books (
                id varchar PRIMARY KEY, filename varchar NOT NULL, title varchar,
                author varchar, character_count integer, chunk_count integer,
                chapter_count integer, storage_key varchar,
                created_at timestamp, updated_at timestamp,
                CONSTRAINT uq_books_storage_key UNIQUE (storage_key)
            )"""))
        with pytest.raises(Exception):
            upgrade(url, monkeypatch)
        with engine.connect() as conn:
            assert {c["name"] for c in inspect(conn).get_columns("books")} == {
                "id", "filename", "title", "author", "character_count",
                "chunk_count", "chapter_count", "storage_key", "created_at", "updated_at",
            }
            if inspect(conn).has_table("alembic_version"):
                assert conn.scalar(text("SELECT count(*) FROM alembic_version")) == 0
    finally:
        engine.dispose()


def test_05_populated_legacy_table_is_preserved(monkeypatch):
    url = make_test_database(branch_url(), "phase_a_populated")
    engine = engine_for(url)
    book_id = str(uuid.uuid4())
    try:
        with engine.begin() as conn:
            conn.execute(text("""CREATE TABLE books (
                id varchar PRIMARY KEY, filename varchar NOT NULL, title varchar,
                author varchar, character_count integer, chunk_count integer,
                chapter_count integer, storage_key varchar,
                created_at timestamp, updated_at timestamp
            )"""))
            conn.execute(text("INSERT INTO books (id, filename) VALUES (:id, :filename)"),
                         {"id": book_id, "filename": "test-owned.txt"})
        with pytest.raises(RuntimeError, match="populated"):
            upgrade(url, monkeypatch)
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT filename FROM books WHERE id=:id"), {"id": book_id}) == "test-owned.txt"
            assert "status" not in {c["name"] for c in inspect(conn).get_columns("books")}
    finally:
        engine.dispose()


def test_06_downgrade_refuses_data_loss(monkeypatch):
    url = branch_url()
    monkeypatch.setenv("MIGRATION_DATABASE_URL", url.render_as_string(hide_password=False))
    monkeypatch.setenv("MIGRATION_EXPECTED_ENDPOINT", os.environ["PHASE_A_EXPECTED_ENDPOINT"])
    with pytest.raises(RuntimeError, match="Destructive downgrade refused"):
        command.downgrade(migration_config(), "base")
    engine = engine_for(url)
    try:
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0001_reconcile_books"
            assert "status" in {c["name"] for c in inspect(conn).get_columns("books")}
    finally:
        engine.dispose()
