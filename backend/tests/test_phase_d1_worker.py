"""SQLite/local-fake durability checks; PostgreSQL concurrency remains opt-in."""

import hashlib
import io
import json
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models import Book, Chapter, IngestionJob, RetrievalChunk, SourceUnit
from app.services import ingestion_index, ingestion_jobs, source_access
from app.services.translation_jobs import create_job


class FakeR2:
    def __init__(self):
        self.objects = {}

    def put(self, stream, key, content_type, sha256):
        content = stream.read()
        assert hashlib.sha256(content).hexdigest() == sha256
        self.objects[key] = content

    def get(self, key):
        return self.objects[key]

    def download(self, key, stream, max_bytes=25 * 1024 * 1024):
        assert len(self.objects[key]) <= max_bytes
        stream.write(self.objects[key])
        stream.seek(0)

    def head(self, key):
        return hashlib.sha256(self.objects[key]).hexdigest()

    def get_range(self, key, start, end):
        return self.objects[key][start:end]


class FakeVectors:
    def __init__(self):
        self.points = {}
        self.fail_once = False

    def upsert(self, collection_name, points, wait):
        if self.fail_once:
            self.fail_once = False
            raise OSError("simulated Qdrant outage")
        for point in points:
            self.points[str(point.id)] = point

    def retrieve(self, collection_name, ids, with_payload, with_vectors):
        return [SimpleNamespace(id=i) for i in ids if i in self.points]


@pytest.fixture
def isolated(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    r2 = FakeR2()
    vectors = FakeVectors()
    monkeypatch.setattr(ingestion_jobs, "object_sha256", r2.head)
    monkeypatch.setattr(ingestion_jobs, "download_to_file", r2.download)
    monkeypatch.setattr(ingestion_jobs, "upload_stream", r2.put)
    monkeypatch.setattr(ingestion_jobs, "download_limited", lambda key, max_bytes: r2.get(key))
    monkeypatch.setattr(source_access, "download_file", r2.get)
    monkeypatch.setattr(source_access, "download_range", r2.get_range)
    source_access._canonical_chapter.cache_clear()
    monkeypatch.setattr(ingestion_index, "ensure_collection", lambda: None)
    monkeypatch.setattr(ingestion_index, "embed_texts",
                        lambda texts: [[float(len(text) % 7)] * 384 for text in texts])
    monkeypatch.setattr(ingestion_index, "get_qdrant_client", lambda: vectors)
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("TRANSLATION_JOB_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MODEL", "d1-test-model")
    yield factory, r2, vectors
    engine.dispose()


def queue_book(factory, r2, text):
    book_id = str(uuid.uuid4())
    key = f"books/{book_id}/original.txt"
    raw = text.encode()
    r2.objects[key] = raw
    original_hash = hashlib.sha256(raw).hexdigest()
    with factory() as db:
        book = Book(id=book_id, filename="synthetic.txt", storage_key=key, size_bytes=len(raw),
                    status="processing", source_format="txt", original_sha256=original_hash)
        job = IngestionJob(id=str(uuid.uuid4()), book_id=book_id, request_key=str(uuid.uuid4()),
            source_format="txt", original_sha256=original_hash,
            canonical_version=hashlib.sha256((original_hash + ":d1-nfc-v1").encode()).hexdigest(),
            status="queued", stage="parse", desired_state="run", lease_generation=0,
            attempts=0, max_attempts=3, expected_sections=0, processed_sections=0,
            expected_chunks=0, indexed_chunks=0, extracted_characters=0,
            warning_count=0, warnings_json="[]")
        db.add_all([book, job])
        db.commit()
        return book_id, job.id


def progress_until_done(factory, job_id, max_steps=8):
    for _ in range(max_steps):
        with factory() as db:
            status = db.get(IngestionJob, job_id).status
        if status in {"ready", "failed", "needs_review", "ocr_required"}:
            return status
        ingestion_jobs.run_once(factory, "worker-restart")
    return status


def test_restart_idempotent_vectors_and_translation_source(isolated):
    factory, r2, vectors = isolated
    text = "Chapter 1\n\nMara met Ilya.\n\nChapter 2\n\nIlya became captain."
    book_id, job_id = queue_book(factory, r2, text)
    assert ingestion_jobs.run_once(factory, "worker-a") == job_id
    with factory() as db:
        job = db.get(IngestionJob, job_id)
        assert job.stage == "index" and job.status == "queued"
        first_unit_id = db.scalar(select(SourceUnit.id).join(Chapter).where(Chapter.book_id == book_id)
                                  .order_by(Chapter.ordinal, SourceUnit.ordinal))
    assert progress_until_done(factory, job_id) == "ready"
    with factory() as db:
        book = db.get(Book, book_id)
        job = db.get(IngestionJob, job_id)
        assert book.status == "ready"
        assert job.indexed_chunks == job.expected_chunks == len(vectors.points)
        assert db.scalar(select(SourceUnit.id).join(Chapter).where(Chapter.book_id == book_id)
                         .order_by(Chapter.ordinal, SourceUnit.ordinal)) == first_unit_id
        chapters = db.scalars(select(Chapter).where(Chapter.book_id == book_id)
                              .order_by(Chapter.ordinal)).all()
        assert "Mara" in source_access.chapter_text(book, chapters[0])
        assert "captain" in source_access.chapter_text(book, chapters[1])
        from app.models.translation import TranslationJob
        translation_job = db.scalar(
            select(TranslationJob).where(
                TranslationJob.book_id == book_id,
                TranslationJob.target_language == "Vietnamese",
            )
        )
        if translation_job is None:
            translation_job = create_job(db, book_id, "Vietnamese", str(uuid.uuid4()),
                max_requests=20, max_tokens=100000, max_cost_microusd=0,
                cost_rate_microusd_per_million=0, max_batch_units=2, max_attempts=3)
        assert translation_job.source_hash == book.normalized_sha256
    ids = set(vectors.points)
    with factory() as db:
        job = db.get(IngestionJob, job_id)
        job.status = "queued"
        job.stage = "index"
        job.indexed_chunks = 0
        db.commit()
    assert progress_until_done(factory, job_id) == "ready"
    assert set(vectors.points) == ids


def test_qdrant_failure_retry_and_lease_fencing(isolated):
    factory, r2, vectors = isolated
    book_id, job_id = queue_book(factory, r2, "Chapter 1\n\nMara and Ilya spoke together.")
    assert ingestion_jobs.run_once(factory, "worker-a") == job_id
    old = ingestion_jobs.claim(factory, "worker-a")
    assert old and old[0] == job_id
    with factory() as db:
        job = db.get(IngestionJob, job_id)
        job.lease_expires_at = ingestion_jobs.db_now(db) - timedelta(seconds=1)
        db.commit()
    new = ingestion_jobs.claim(factory, "worker-b")
    assert new and new[1] != old[1]
    with factory() as db:
        assert ingestion_jobs.owns(db, job_id, old[1]) is None
        db.rollback()
    vectors.fail_once = True
    ingestion_jobs.process_claim(factory, *new)
    with factory() as db:
        job = db.get(IngestionJob, job_id)
        assert job.status == "waiting_retry" and job.attempts == 2
        job.next_attempt_at = ingestion_jobs.db_now(db) - timedelta(seconds=1)
        db.commit()
    assert progress_until_done(factory, job_id) == "ready"
    with factory() as db:
        job = db.get(IngestionJob, job_id)
        assert job.indexed_chunks == job.expected_chunks == len(vectors.points)


def test_missing_vector_prevents_ready(isolated):
    factory, r2, vectors = isolated
    _, job_id = queue_book(factory, r2, "Chapter 1\n\nMara spoke.\n\nIlya answered.")
    ingestion_jobs.run_once(factory, "worker-a")
    ingestion_jobs.run_once(factory, "worker-a")
    with factory() as db:
        assert db.get(IngestionJob, job_id).stage == "verify"
    vectors.points.clear()
    ingestion_jobs.run_once(factory, "worker-a")
    with factory() as db:
        job = db.get(IngestionJob, job_id)
        assert job.status == "waiting_retry"
        assert db.get(Book, job.book_id).status != "ready"


def test_uncertain_metadata_commit_retries_without_new_ids(isolated):
    factory, r2, vectors = isolated
    engine = factory.kw["bind"]
    fail = {"once": True}
    class UncertainSession(Session):
        def commit(self):
            if fail["once"] and any(isinstance(value, Book) and value.normalized_storage_key
                                     for value in self.dirty):
                fail["once"] = False
                raise OSError("simulated uncertain commit")
            return super().commit()
    uncertain = sessionmaker(engine, class_=UncertainSession, expire_on_commit=False)
    book_id, job_id = queue_book(uncertain, r2, "Chapter 1\n\nMara greeted Ilya.")
    ingestion_jobs.run_once(uncertain, "worker-a")
    with uncertain() as db:
        job = db.get(IngestionJob, job_id)
        assert job.status == "waiting_retry" and job.stage == "parse"
        assert db.get(Book, book_id).normalized_storage_key is None
        job.next_attempt_at = ingestion_jobs.db_now(db) - timedelta(seconds=1)
        db.commit()
    assert progress_until_done(uncertain, job_id) == "ready"
    with uncertain() as db:
        assert db.scalar(select(func.count(Chapter.id)).where(Chapter.book_id == book_id)) == 1
    assert len(vectors.points) == 1


def test_long_book_covers_beginning_middle_end(isolated):
    factory, r2, vectors = isolated
    text = "\n\n".join(f"Chapter {i}\n\nMara and Ilya discuss the harbor {i}. " + "The lamps glow. " * 55
                        for i in range(1, 121))
    book_id, job_id = queue_book(factory, r2, text)
    assert progress_until_done(factory, job_id) == "ready"
    with factory() as db:
        job = db.get(IngestionJob, job_id)
        assert job.expected_chunks > 50
        chunks = db.scalars(select(RetrievalChunk).where(RetrievalChunk.book_id == book_id)
                            .order_by(RetrievalChunk.ordinal)).all()
        assert chunks[0].source_start == 0
        assert chunks[-1].source_end == job.extracted_characters
        assert chunks[len(chunks) // 2].id in vectors.points
