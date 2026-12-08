import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, delete, inspect, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.models import (Book, Chapter, SourceUnit, ChapterSummary, ChapterSummaryRevision,
                        TranslationRun, TranslationRevision, TranslationJob, TranslationAttempt,
                        TranslationProposal, TranslationStaleUnit, GlossaryEntry, GlossaryRevision,
                        CharacterFact, CharacterFactRevision)
from app.models.translation import TranslationFallbackProposal, TranslationProviderSegment
from app.services import chapter_translation as chapter_service
from app.services import translation_worker as worker
from app.services.translation_jobs import create_job
from app.services.translation import ProviderBatchResult, RecapResult, UnitTranslation


def test_isolated_neon_claim_recovery_and_completion(monkeypatch):
    raw = os.getenv("PHASE_C_TEST_DATABASE_URL")
    expected = os.getenv("PHASE_C_EXPECTED_ENDPOINT")
    if not raw or not expected:
        pytest.skip("Phase C Neon test requires an explicit isolated branch URL and endpoint")
    host = make_url(raw).host or ""
    assert expected != "ep-aged-field-bizqb4wg" and host.startswith(expected + ".")
    assert "-pooler" not in host
    engine = create_engine(make_url(raw).set(drivername="postgresql+psycopg"), pool_size=4)
    factory = sessionmaker(engine, expire_on_commit=False)
    book_id = str(uuid.uuid4())
    source = "Chapter 1\nMara met Ilya.\nChapter 2\nIlya became captain."
    key = f"phase-c-test/{book_id}/original.txt"
    monkeypatch.setattr(chapter_service, "download_file", lambda requested: source.encode() if requested == key else None)
    monkeypatch.setattr(worker, "source_text", lambda book: source)
    monkeypatch.setattr(worker, "translate_units", lambda units, language, context, provider, model, cap:
        ProviderBatchResult(translations=[UnitTranslation(unit_id=unit_id, translated_text="Translated " + text)
                                          for unit_id, text in units], input_tokens=10, output_tokens=10))
    monkeypatch.setattr(worker, "generate_recap", lambda passages, previous, provider, model:
        RecapResult(summary="Cited recap", source_unit_ids=[unit_id for unit_id, _ in passages],
                    input_tokens=10, output_tokens=10))
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("TRANSLATION_JOB_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MODEL", "phase-c-test-model")
    with engine.connect() as conn:
        assert inspect(conn).has_table("translation_jobs")
    try:
        with factory() as db:
            db.add(Book(id=book_id, filename="phase-c-test.txt", storage_key=key, status="ready"))
            db.commit()
        with factory() as db:
            job = create_job(db, book_id, "Vietnamese", str(uuid.uuid4()),
                max_requests=30, max_tokens=100000, max_cost_microusd=0,
                cost_rate_microusd_per_million=0, max_batch_units=2, max_attempts=3)
            job_id = job.id
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(lambda owner: worker.claim(factory, owner, job_id), ("worker-a", "worker-b")))
        accepted = [claim for claim in claims if claim is not None]
        assert len(accepted) == 1
        old = accepted[0]
        with factory() as db:
            job = db.get(TranslationJob, job_id)
            job.lease_expires_at = worker.db_now(db) - timedelta(seconds=1)
            db.commit()
        new = worker.claim(factory, "worker-restart", job_id)
        assert new and new[1] != old[1]
        with factory() as db:
            assert worker.owns(db, job_id, old[1]) is None
            db.rollback()
        worker.process_claim(factory, *new)
        for _ in range(30):
            with factory() as db:
                if db.get(TranslationJob, job_id).status == "completed":
                    break
            worker.run_once(factory, "worker-restart", job_id)
        with factory() as db:
            job = db.get(TranslationJob, job_id)
            assert job.status == "completed", (job.error_code, job.error_detail, job.requests_used)
            assert job.completed_units == job.total_units == 2
            rows = db.scalars(select(TranslationRevision).where(TranslationRevision.job_id == job_id)).all()
            assert len(rows) == len({(r.unit_id, r.input_fingerprint) for r in rows}) == 2
    finally:
        with factory() as db:
            chapter_ids = select(Chapter.id).where(Chapter.book_id == book_id)
            unit_ids = select(SourceUnit.id).where(SourceUnit.chapter_id.in_(chapter_ids))
            job_ids = select(TranslationJob.id).where(TranslationJob.book_id == book_id)
            summary_ids = select(ChapterSummary.id).where(ChapterSummary.chapter_id.in_(chapter_ids))
            glossary_ids = select(GlossaryEntry.id).where(GlossaryEntry.book_id == book_id)
            fact_ids = select(CharacterFact.id).where(CharacterFact.book_id == book_id)
            db.execute(delete(TranslationStaleUnit).where(TranslationStaleUnit.job_id.in_(job_ids)))
            db.execute(delete(TranslationAttempt).where(TranslationAttempt.job_id.in_(job_ids)))
            db.execute(delete(TranslationProposal).where(TranslationProposal.job_id.in_(job_ids)))
            db.execute(delete(TranslationFallbackProposal).where(TranslationFallbackProposal.job_id.in_(job_ids)))
            db.execute(delete(TranslationProviderSegment).where(TranslationProviderSegment.job_id.in_(job_ids)))
            db.execute(delete(TranslationRevision).where(TranslationRevision.unit_id.in_(unit_ids)))
            db.execute(delete(TranslationJob).where(TranslationJob.id.in_(job_ids)))
            db.execute(delete(TranslationRun).where(TranslationRun.chapter_id.in_(chapter_ids)))
            db.execute(delete(ChapterSummaryRevision).where(ChapterSummaryRevision.summary_id.in_(summary_ids)))
            db.execute(delete(ChapterSummary).where(ChapterSummary.id.in_(summary_ids)))
            db.execute(delete(SourceUnit).where(SourceUnit.id.in_(unit_ids)))
            db.execute(delete(Chapter).where(Chapter.id.in_(chapter_ids)))
            db.execute(delete(GlossaryRevision).where(GlossaryRevision.entry_id.in_(glossary_ids)))
            db.execute(delete(GlossaryEntry).where(GlossaryEntry.id.in_(glossary_ids)))
            db.execute(delete(CharacterFactRevision).where(CharacterFactRevision.fact_id.in_(fact_ids)))
            db.execute(delete(CharacterFact).where(CharacterFact.id.in_(fact_ids)))
            db.execute(delete(Book).where(Book.id == book_id))
            db.commit()
        engine.dispose()
