import hashlib
import json
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models import (Book, Chapter, RetrievalChunk, SourceUnit, SourceVersion, TranslationJob,
                        User)
from app.services.source_reprocessing import activate
from app.services.translation_jobs import control_job, create_job, job_progress


def test_candidate_is_not_active_until_authorized_compare_and_swap(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    owner, other, book_id = [str(uuid.uuid4()) for _ in range(3)]
    old, new = "a" * 64, "b" * 64
    source = "A source passage."
    digest = hashlib.sha256(source.encode()).hexdigest()
    chapter_id, unit_id, chunk_id, job_id = [str(uuid.uuid4()) for _ in range(4)]
    with factory() as db:
        db.add_all([User(id=owner, email="structure-owner@example.test", password_hash="x"),
                    User(id=other, email="structure-other@example.test", password_hash="x")])
        db.add(Book(id=book_id, owner_id=owner, filename="sample.pdf", status="ready",
            storage_key=f"users/{owner}/books/{book_id}/original.pdf",
            source_format="pdf", original_sha256="c" * 64, canonical_version=old,
            normalized_storage_key=f"users/{owner}/books/{book_id}/canonical/{old}/source.txt",
            normalized_sha256="d" * 64, chapter_count=1, chunk_count=1,
            character_count=len(source)))
        for version, status in [(old, "active"), (new, "ready")]:
            db.add(SourceVersion(id=str(uuid.uuid4()), book_id=book_id, owner_id=owner,
                canonical_version=version, original_sha256="c" * 64,
                normalized_sha256="d" * 64,
                normalized_storage_key=f"users/{owner}/books/{book_id}/canonical/{version}/source.txt",
                structure_version="test", settings_hash="f" * 64, status=status,
                chapter_count=1, unit_count=1, chunk_count=1,
                warnings_json="[]", comparison_json="{}"))
        db.add(Chapter(id=chapter_id, book_id=book_id, ordinal=1, title="Chapter One",
            source_start=0, source_end=len(source), source_hash=digest,
            canonical_version=new))
        db.add(SourceUnit(id=unit_id, chapter_id=chapter_id, ordinal=1,
            source_start=0, source_end=len(source), source_hash=digest,
            canonical_version=new))
        db.add(RetrievalChunk(id=chunk_id, book_id=book_id, canonical_version=new,
            chapter_id=chapter_id, ordinal=1, source_start=0,
            source_end=len(source), source_hash=digest, locator_json="{}"))
        db.add(TranslationJob(id=job_id, book_id=book_id, target_language="Vietnamese",
            provider="ollama", model="mock", prompt_version="test", source_hash="d" * 64,
            source_version=old, request_key=str(uuid.uuid4()), status="failed",
            max_attempts=3, max_requests=10, max_tokens=1000,
            max_cost_microusd=0, cost_rate_microusd_per_million=0,
            max_batch_units=1, total_units=1))
        db.commit()
    with factory() as db:
        assert db.get(Book, book_id).canonical_version == old
        candidate = db.scalar(select(SourceVersion).where(SourceVersion.canonical_version == new))
        with pytest.raises(HTTPException) as error:
            activate(db, book_id, candidate.id, other, old)
        assert error.value.status_code == 404
        db.rollback()
        activated = activate(db, book_id, candidate.id, owner, old)
        assert activated.status == "active"
    with factory() as db:
        assert db.get(Book, book_id).canonical_version == new
        assert db.scalar(select(SourceVersion.status).where(
            SourceVersion.book_id == book_id, SourceVersion.canonical_version == old)) == "historical"
        assert db.get(Chapter, chapter_id).source_hash == digest
        historical_job = db.get(TranslationJob, job_id)
        assert historical_job.source_version == old
        assert job_progress(db, historical_job)["total_units"] == 0
        with pytest.raises(HTTPException) as error:
            control_job(db, historical_job, "retry")
        assert error.value.status_code == 409
        candidate = db.scalar(select(SourceVersion).where(SourceVersion.canonical_version == new))
        with pytest.raises(HTTPException) as error:
            activate(db, book_id, candidate.id, owner, old)
        assert error.value.status_code == 409
        db.rollback()
        monkeypatch.setattr("app.services.translation_jobs.provider_config",
                            lambda for_job=False: ("ollama", "mock"))
        new_job = create_job(db, book_id, "Vietnamese", str(uuid.uuid4()),
            max_requests=10, max_tokens=1000, max_cost_microusd=0,
            cost_rate_microusd_per_million=0, max_batch_units=1, max_attempts=2)
        assert new_job.source_version == new
        assert job_progress(db, new_job)["total_units"] == 1
    engine.dispose()
