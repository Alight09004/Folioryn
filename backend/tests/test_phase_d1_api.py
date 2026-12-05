"""HTTP contracts with isolated SQLite and in-memory object storage."""

import hashlib
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.main import app
from app.models import Book, Chapter, IngestionJob, SourceUnit
from app.routers import ingestion
from app.services import source_access


@pytest.fixture
def client(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    objects = {}
    def get_session():
        with factory() as db:
            yield db
    def upload(stream, key, content_type, sha256):
        content = stream.read()
        assert hashlib.sha256(content).hexdigest() == sha256
        objects[key] = content
    monkeypatch.setenv("PHASE_D1_PRIVATE_ENABLED", "1")
    monkeypatch.setattr(ingestion, "TEMP_ROOT", tmp_path)
    monkeypatch.setattr(ingestion, "upload_stream", upload)
    monkeypatch.setattr(ingestion, "object_sha256", lambda key: hashlib.sha256(objects[key]).hexdigest())
    app.dependency_overrides[get_db] = get_session
    with TestClient(app) as test_client:
        yield test_client, factory, objects
    app.dependency_overrides.clear()
    engine.dispose()


def test_upload_idempotency_and_status(client):
    http, factory, objects = client
    body = b"Chapter 1\n\nMara met Ilya."
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    first = http.post("/ingestion/upload", files={"file": ("book.txt", body)}, headers=headers)
    assert first.status_code == 202, first.text
    data = first.json()
    assert data["status"] == "queued" and data["stage"] == "parse"
    repeated = http.post("/ingestion/upload", files={"file": ("book.txt", body)}, headers=headers)
    assert repeated.status_code == 202 and repeated.json()["id"] == data["id"]
    conflict = http.post("/ingestion/upload", files={"file": ("book.txt", b"different")}, headers=headers)
    assert conflict.status_code == 409
    assert http.get(f"/ingestion/jobs/{data['id']}").json()["book_id"] == data["book_id"]
    with factory() as db:
        assert db.get(Book, data["book_id"]).status == "processing"
        assert db.get(IngestionJob, data["id"]).original_sha256 == hashlib.sha256(body).hexdigest()
    assert len(objects) == 1


def test_invalid_uploads_and_r2_failure(client, monkeypatch):
    http, factory, objects = client
    assert http.post("/ingestion/upload", files={"file": ("bad.exe", b"hello")}).status_code == 400
    assert http.post("/ingestion/upload", files={"file": ("bad.pdf", b"not a PDF")}).status_code == 400
    assert http.post("/ingestion/upload", files={"file": ("empty.txt", b"")}).status_code == 400
    monkeypatch.setattr(ingestion, "MAX_UPLOAD", 10)
    assert http.post("/ingestion/upload", files={"file": ("large.txt", b"a" * 11)}).status_code == 413
    monkeypatch.setattr(ingestion, "MAX_UPLOAD", 25 * 1024 * 1024)
    def fail(*args):
        raise OSError("internal storage detail should not be returned")
    monkeypatch.setattr(ingestion, "upload_stream", fail)
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    failed = http.post("/ingestion/upload", files={"file": ("book.txt", b"Mara spoke.")}, headers=headers)
    assert failed.status_code == 502
    assert "internal storage detail" not in failed.text
    with factory() as db:
        job = db.query(IngestionJob).one()
        assert job.status == "failed" and db.get(Book, job.book_id).status == "failed"
        original_job = job.id
    monkeypatch.setattr(ingestion, "upload_stream",
                        lambda stream, key, content_type, sha256: objects.__setitem__(key, stream.read()))
    repeated = http.post("/ingestion/upload", files={"file": ("book.txt", b"Mara spoke.")}, headers=headers)
    assert repeated.status_code == 202 and repeated.json()["id"] == original_job


def test_private_flag_blocks_ingestion(client, monkeypatch):
    http, _, _ = client
    monkeypatch.setenv("PHASE_D1_PRIVATE_ENABLED", "0")
    assert http.get("/ingestion/jobs/missing").status_code == 503


def test_source_ranges_review_and_cancel(client, monkeypatch):
    http, factory, objects = client
    raw = b"Chapter 1\n\nMara met Ilya."
    uploaded = http.post("/ingestion/upload", files={"file": ("book.txt", raw)}).json()
    book_id, job_id = uploaded["book_id"], uploaded["id"]
    normalized_key = f"books/{book_id}/canonical/test/source.txt"
    objects[normalized_key] = raw
    chapter_id = str(uuid.uuid4())
    unit_id = str(uuid.uuid4())
    monkeypatch.setattr(source_access, "download_range",
                        lambda key, start, end: objects[key][start:end])
    source_access._canonical_chapter.cache_clear()
    with factory() as db:
        book = db.get(Book, book_id)
        book.normalized_storage_key = normalized_key
        book.normalized_sha256 = hashlib.sha256(raw).hexdigest()
        book.canonical_version = "test"
        book.status = "ready"
        db.add(Chapter(id=chapter_id, book_id=book_id, ordinal=1, title="Chapter 1",
            source_start=0, source_end=len(raw), source_hash=hashlib.sha256(raw).hexdigest(),
            source_byte_start=0, source_byte_end=len(raw), canonical_version="test"))
        db.add(SourceUnit(id=unit_id, chapter_id=chapter_id, ordinal=1,
            source_start=0, source_end=len(raw), source_hash=hashlib.sha256(raw).hexdigest()))
        db.commit()
    response = http.get(f"/ingestion/books/{book_id}/chapters/{chapter_id}/source?offset=0&limit=9")
    assert response.status_code == 200
    assert response.json()["text"] == "Chapter 1"
    assert response.json()["units"][0]["id"] == unit_id
    assert http.get(f"/ingestion/books/{book_id}/chapters/missing/source").status_code == 404
    with factory() as db:
        book = db.get(Book, book_id)
        book.status = "processing"
        job = db.get(IngestionJob, job_id)
        job.status = "needs_review"
        db.commit()
    assert http.get(f"/ingestion/books/{book_id}/chapters/{chapter_id}/source").status_code == 409
    review = http.post(f"/ingestion/jobs/{job_id}/accept-review",
        json={"reason": "I checked every visible page anchor"})
    assert review.status_code == 200 and review.json()["status"] == "queued"
    canceled = http.post(f"/ingestion/jobs/{job_id}/cancel")
    assert canceled.status_code == 200 and canceled.json()["status"] == "canceled"
