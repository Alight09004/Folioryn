
import uuid
import json
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.main import app
from app.models import (Book, Chapter, TranslationJob, TranslationProposal, TranslationRevision,
                        TranslationStaleUnit)
from app.services import chapter_translation as chapter_service
from app.services import translation_worker as worker
from app.services.translation import ProviderBatchResult, RecapResult, UnitTranslation

FIXTURES = Path(__file__).parent / "fixtures"
STORY = (FIXTURES / "phase_c_literary.txt").read_text(encoding="utf-8")
EXPECTATIONS = json.loads((FIXTURES / "phase_c_expected.json").read_text(encoding="utf-8"))


@pytest.fixture
def harness(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    book_id = str(uuid.uuid4())
    with factory() as db:
        db.add(Book(id=book_id, filename="phase-c.txt", storage_key=f"test/{book_id}.txt", status="ready"))
        db.commit()
    monkeypatch.setattr(chapter_service, "download_file", lambda key: STORY.encode())
    monkeypatch.setattr(chapter_service, "MAX_UNIT_CHARS", 100)
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("TRANSLATION_JOB_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MODEL", "mock-model")
    monkeypatch.setenv("PHASE_C_PRIVATE_ENABLED", "1")
    calls = []
    contexts = []
    def translate(units, language, context, provider, model, output_cap):
        calls.append([key for key, _ in units])
        contexts.append(context)
        assert provider == "ollama" and model == "mock-model"
        return ProviderBatchResult(translations=[UnitTranslation(unit_id=key, translated_text="Bản dịch " + text)
                                                 for key, text in units], input_tokens=20, output_tokens=20)
    def recap(passages, previous, provider, model):
        return RecapResult(summary=(previous + " " + " ".join(text[:50] for _, text in passages))[-900:],
            source_unit_ids=[key for key, _ in passages], suggestions=[{
                "kind": "character", "value": {"character_name": "Ilya", "fact_kind": "address",
                "fact_key": "Mara", "fact_value": "Captain"},
                "source_unit_ids": [passages[-1][0]]}], input_tokens=10, output_tokens=10)
    monkeypatch.setattr(worker, "translate_units", translate)
    monkeypatch.setattr(worker, "generate_recap", recap)
    def dependency():
        with factory() as db:
            yield db
    app.dependency_overrides[get_db] = dependency
    try:
        yield TestClient(app), factory, book_id, calls, contexts, monkeypatch
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def create(client, book_id, **overrides):
    body = {"target_language": "Vietnamese", "max_requests": 100,
            "max_tokens": 500000, "max_batch_units": 4, "max_attempts": 3}
    body.update(overrides)
    response = client.post(f"/translation/books/{book_id}/jobs", json=body,
                           headers={"Idempotency-Key": str(uuid.uuid4())})
    assert response.status_code == 202, response.text
    return response.json()["id"]


def step_until(factory, job_id, terminal=("completed",), limit=100):
    for _ in range(limit):
        worker.run_once(factory, "test-worker")
        with factory() as db:
            status = db.get(TranslationJob, job_id).status
            if status in terminal:
                return status
    with factory() as db:
        job = db.get(TranslationJob, job_id)
        raise AssertionError(f"job did not reach {terminal}; last state {status}, error {job.error_code}, requests {job.requests_used}")


def test_multichapter_completion_recaps_and_progress(harness):
    client, factory, book_id, calls, contexts, _ = harness
    assert len(client.get(f"/translation/books/{book_id}/chapters").json()) == EXPECTATIONS["chapters"]
    with factory() as db:
        assert db.scalars(select(Chapter).where(Chapter.book_id == book_id)).all() == []
    preview_chapter = client.get(f"/translation/books/{book_id}/chapters").json()[0]["id"]
    assert client.post(f"/translation/books/{book_id}/chapters/{preview_chapter}/translate",
        json={"target_language": "Vietnamese"}).status_code == 409
    job_id = create(client, book_id)
    assert step_until(factory, job_id) == "completed"
    detail = client.get(f"/translation/jobs/{job_id}").json()
    assert detail["completed_units"] == detail["total_units"] > 3
    assert detail["stale_units"] == 0
    assert any(len(batch) > 1 for batch in calls)
    result = client.get(f"/translation/jobs/{job_id}/translations?limit=2&offset=0")
    assert result.status_code == 200
    assert len(result.json()["units"]) == 2
    assert all(row["translated_text"] and not row["stale"] for row in result.json()["units"])
    summaries = [p for p in client.get(f"/translation/jobs/{job_id}/proposals?limit=100").json()
                 if p["kind"] == "summary"]
    assert len(summaries) >= 3
    assert all(p["source_unit_ids"] for p in summaries)
    assert any("UNAPPROVED WORKING RECAP" in c for c in contexts)
    assert all("future escape route" not in c for c in contexts[:2])
    with factory() as db:
        revisions = db.scalars(select(TranslationRevision).where(TranslationRevision.job_id == job_id)).all()
        assert len({r.unit_id for r in revisions}) == detail["total_units"]
        assert all(r.input_fingerprint for r in revisions)


def test_crash_reclaim_and_fencing(harness):
    client, factory, book_id, calls, contexts, _ = harness
    job_id = create(client, book_id)
    first = worker.claim(factory, "worker-1")
    assert first and first[0] == job_id
    assert worker.claim(factory, "worker-2") is None
    with factory() as db:
        job = db.get(TranslationJob, job_id)
        job.lease_expires_at = worker.db_now(db) - timedelta(seconds=1)
        db.commit()
    second = worker.claim(factory, "worker-2")
    assert second and second[1] != first[1]
    with factory() as db:
        assert worker.owns(db, job_id, first[1]) is None
        db.rollback()
    worker.process_claim(factory, *second)
    assert step_until(factory, job_id) == "completed"
    with factory() as db:
        rows = db.scalars(select(TranslationRevision).where(TranslationRevision.job_id == job_id)).all()
        assert len({(r.unit_id, r.input_fingerprint) for r in rows}) == len(rows)


def test_pause_resume_cancel_and_budget(harness):
    client, factory, book_id, calls, contexts, _ = harness
    job_id = create(client, book_id, max_requests=1)
    assert client.post(f"/translation/jobs/{job_id}/pause").json()["status"] == "paused"
    assert worker.run_once(factory, "worker") is None
    assert client.post(f"/translation/jobs/{job_id}/resume").json()["status"] == "queued"
    assert step_until(factory, job_id, ("failed",)) == "failed"
    detail = client.get(f"/translation/jobs/{job_id}").json()
    assert detail["error_code"] == "budget_exhausted" and detail["requests_used"] == 1
    assert client.post(f"/translation/jobs/{job_id}/retry").status_code == 409
    other = create(client, book_id)
    assert client.post(f"/translation/jobs/{other}/cancel").json()["status"] == "canceled"
    assert worker.run_once(factory, "worker") is None


def test_bad_batch_falls_back_then_preserves_unit_ids(harness):
    client, factory, book_id, calls, contexts, monkeypatch = harness
    original = worker.translate_units
    def bad_batch(units, *args):
        if len(units) > 1:
            raise ValueError("out of order unit IDs")
        return original(units, *args)
    monkeypatch.setattr(worker, "translate_units", bad_batch)
    job_id = create(client, book_id)
    assert step_until(factory, job_id) == "completed"
    with factory() as db:
        job = db.get(TranslationJob, job_id)
        assert job.max_batch_units == 1
        assert job.requests_used <= job.max_requests


def test_memory_approval_marks_machine_work_stale(harness):
    client, factory, book_id, calls, contexts, _ = harness
    job_id = create(client, book_id)
    assert step_until(factory, job_id) == "completed"
    proposals = client.get(f"/translation/jobs/{job_id}/proposals?limit=100").json()
    character = next(p for p in proposals if p["kind"] == "character")
    reviewed = client.post(f"/translation/jobs/{job_id}/proposals/{character['id']}/review",
        json={"decision": "approve", "provenance": "editor"})
    assert reviewed.status_code == 200, reviewed.text
    detail = client.get(f"/translation/jobs/{job_id}").json()
    assert detail["status"] == "needs_review" and detail["stale_units"] > 0
    with factory() as db:
        assert db.scalars(select(TranslationStaleUnit).where(TranslationStaleUnit.job_id == job_id)).all()


def test_approved_recap_creates_history_and_stales_later_chapters(harness):
    from app.models import ChapterSummary, ChapterSummaryRevision
    client, factory, book_id, calls, contexts, _ = harness
    job_id = create(client, book_id)
    assert step_until(factory, job_id) == "completed"
    proposals = client.get(f"/translation/jobs/{job_id}/proposals?limit=100").json()
    first_summary = next(p for p in proposals if p["kind"] == "summary" and p["source_max_chapter"] == 1)
    response = client.post(f"/translation/jobs/{job_id}/proposals/{first_summary['id']}/review",
        json={"decision": "approve", "provenance": "human reviewer"})
    assert response.status_code == 200, response.text
    with factory() as db:
        summary = db.scalar(select(ChapterSummary).where(ChapterSummary.chapter_id ==
            db.scalar(select(Chapter.id).where(Chapter.book_id == book_id, Chapter.ordinal == 1))))
        assert summary.approval == "approved"
        history = db.scalars(select(ChapterSummaryRevision).where(
            ChapterSummaryRevision.summary_id == summary.id)).all()
        assert len(history) == 1
    assert client.get(f"/translation/jobs/{job_id}").json()["stale_units"] > 0


@pytest.mark.parametrize("failure", ["timeout", "rate_limit"])
def test_retry_limit_classifies_provider_failures(harness, failure):
    from fastapi import HTTPException
    client, factory, book_id, calls, contexts, monkeypatch = harness
    def fail(*args):
        if failure == "rate_limit":
            raise HTTPException(429, "simulated provider detail")
        raise TimeoutError("simulated provider detail")
    monkeypatch.setattr(worker, "translate_units", fail)
    job_id = create(client, book_id, max_attempts=2)
    worker.run_once(factory, "worker")
    with factory() as db:
        job = db.get(TranslationJob, job_id)
        assert job.status == "waiting_retry"
        assert job.error_code == ("rate_limit" if failure == "rate_limit" else "timeout_or_connection")
        job.next_attempt_at = worker.db_now(db) - timedelta(seconds=1)
        db.commit()
    worker.run_once(factory, "worker")
    with factory() as db:
        assert db.get(TranslationJob, job_id).status == "failed"
        assert db.get(TranslationJob, job_id).requests_used == 2


def test_uncertain_commit_reconciles_before_new_call(harness):
    client, factory, book_id, calls, contexts, monkeypatch = harness
    job_id = create(client, book_id)
    base_engine = factory.kw["bind"]
    class UncertainSession(Session):
        failed_once = False
        saw_revision = False
        def flush(self, *args, **kwargs):
            if any(isinstance(x, TranslationRevision) for x in self.new):
                self.saw_revision = True
            return super().flush(*args, **kwargs)
        def commit(self):
            accepted = self.saw_revision or any(isinstance(x, TranslationRevision) for x in self.new)
            super().commit()
            self.saw_revision = False
            if accepted and not UncertainSession.failed_once:
                UncertainSession.failed_once = True
                raise RuntimeError("lost acknowledgement after commit")
    uncertain_factory = sessionmaker(base_engine, class_=UncertainSession, expire_on_commit=False)
    worker.run_once(uncertain_factory, "worker")
    with factory() as db:
        job = db.get(TranslationJob, job_id)
        assert job.status == "queued"
    first_batch = set(calls[0])
    first_count = len(calls)
    assert step_until(factory, job_id) == "completed"
    with factory() as db:
        rows = db.scalars(select(TranslationRevision).where(TranslationRevision.job_id == job_id)).all()
        assert len({(r.unit_id, r.input_fingerprint) for r in rows}) == len(rows)
    assert len(calls) >= first_count
    assert all(sum(unit_id in batch for batch in calls) == 1 for unit_id in first_batch)


def test_missing_recap_prevents_completion(harness):
    client, factory, book_id, calls, contexts, monkeypatch = harness
    monkeypatch.setattr(worker, "generate_recap", lambda *a: (_ for _ in ()).throw(ValueError("bad recap")))
    job_id = create(client, book_id, max_attempts=2)
    for _ in range(4):
        worker.run_once(factory, "worker")
        with factory() as db:
            job = db.get(TranslationJob, job_id)
            if job.status == "waiting_retry":
                job.next_attempt_at = worker.db_now(db) - timedelta(seconds=1)
                db.commit()
            if job.status == "failed":
                break
    with factory() as db:
        job = db.get(TranslationJob, job_id)
        assert job.status != "completed"


def test_unknown_usage_stays_conservatively_reserved(harness):
    client, factory, book_id, calls, contexts, monkeypatch = harness
    original = worker.translate_units
    def no_usage(*args):
        result = original(*args)
        result.input_tokens = None
        result.output_tokens = None
        return result
    monkeypatch.setattr(worker, "translate_units", no_usage)
    job_id = create(client, book_id)
    worker.run_once(factory, "worker")
    with factory() as db:
        job = db.get(TranslationJob, job_id)
        assert job.tokens_used > 0 and job.requests_used == 1


def test_misaligned_batch_retries_as_single_units(harness):
    client, factory, book_id, calls, contexts, monkeypatch = harness
    original = worker.translate_units
    def wrong(units, *args):
        if len(units) > 1:
            return ProviderBatchResult(translations=[UnitTranslation(unit_id=units[-1][0], translated_text="wrong")])
        return original(units, *args)
    monkeypatch.setattr(worker, "translate_units", wrong)
    job_id = create(client, book_id)
    assert step_until(factory, job_id) == "completed"
    with factory() as db:
        assert db.get(TranslationJob, job_id).max_batch_units == 1
        rows = db.scalars(select(TranslationRevision).where(TranslationRevision.job_id == job_id)).all()
        assert len({r.unit_id for r in rows}) == len(rows)


def test_future_approved_fact_and_suggestion_do_not_enter_earlier_context(harness):
    from app.models import CharacterFact
    client, factory, book_id, calls, contexts, monkeypatch = harness
    with factory() as db:
        db.add(CharacterFact(book_id=book_id, character_name="Ilya", fact_kind="relationship",
            fact_key="Mara", fact_value="secret future ally", valid_from=1,
            known_from_chapter=3, approval="approved", provenance="reader"))
        db.commit()
    job_id = create(client, book_id)
    assert step_until(factory, job_id) == "completed"
    assert all("secret future ally" not in context for context in contexts[:2])
    assert all("CHARACTER Ilya" not in context for context in contexts[:2])
    assert any("UNAPPROVED WORKING RECAP" in context for context in contexts)


def test_cost_ceiling_stops_before_provider_call(harness, monkeypatch):
    client, factory, book_id, calls, contexts, _ = harness
    monkeypatch.setenv("PHASE_C_HARD_MAX_COST_MICROUSD", "10")
    response = client.post(f"/translation/books/{book_id}/jobs", json={
        "target_language": "Vietnamese", "max_cost_microusd": 11})
    assert response.status_code == 422
    assert calls == []


def test_partial_locked_term_failure_keeps_valid_batch_output(harness):
    client, factory, book_id, calls, contexts, monkeypatch = harness
    term = client.post(f"/translation/books/{book_id}/glossary", json={
        "source_term": "Mara", "target_language": "Vietnamese", "translation": "Ma-ra",
        "locked": True, "approval": "approved", "provenance": "editor",
        "known_from_chapter": 1})
    assert term.status_code == 201
    first_batch = True
    def partial(units, *args):
        nonlocal first_batch
        outputs = [UnitTranslation(unit_id=key, translated_text="Ma-ra " + text) for key, text in units]
        if first_batch and len(outputs) > 1:
            outputs[-1].translated_text = "inconsistent translation"
            first_batch = False
        return ProviderBatchResult(translations=outputs, input_tokens=10, output_tokens=10)
    monkeypatch.setattr(worker, "translate_units", partial)
    job_id = create(client, book_id)
    worker.run_once(factory, "worker")
    with factory() as db:
        job = db.get(TranslationJob, job_id)
        assert job.max_batch_units <= 2
        assert db.scalars(select(TranslationRevision).where(TranslationRevision.job_id == job_id)).all()
    assert step_until(factory, job_id) == "completed"


def test_human_correction_survives_stale_refresh(harness):
    client, factory, book_id, calls, contexts, monkeypatch = harness
    job_id = create(client, book_id)
    assert step_until(factory, job_id) == "completed"
    chapters = client.get(f"/translation/books/{book_id}/chapters").json()
    first = chapters[0]["id"]
    rows = client.get(f"/translation/books/{book_id}/chapters/{first}/translations?target_language=Vietnamese").json()
    unit_id = rows[0]["unit_id"]
    response = client.post(f"/translation/books/{book_id}/chapters/{first}/units/{unit_id}/corrections",
        json={"target_language": "Vietnamese", "translated_text": "Human approved passage"})
    assert response.status_code == 201, response.text
    assert client.get(f"/translation/jobs/{job_id}").json()["status"] == "needs_review"
    assert client.post(f"/translation/jobs/{job_id}/resume").status_code == 200
    assert step_until(factory, job_id) == "completed"
    with factory() as db:
        revisions = db.scalars(select(TranslationRevision).where(
            TranslationRevision.unit_id == unit_id).order_by(TranslationRevision.revision)).all()
        assert revisions[-1].provider == "human"
        assert revisions[-1].translated_text == "Human approved passage"


def test_expired_worker_response_is_fenced(harness):
    client, factory, book_id, calls, contexts, monkeypatch = harness
    job_id = create(client, book_id)
    original = worker.translate_units
    replacement = []
    def stolen_lease(*args):
        if not replacement:
            with factory() as db:
                job = db.get(TranslationJob, job_id)
                job.lease_expires_at = worker.db_now(db) - timedelta(seconds=1)
                db.commit()
            replacement.append(worker.claim(factory, "replacement"))
        return original(*args)
    monkeypatch.setattr(worker, "translate_units", stolen_lease)
    worker.run_once(factory, "expired")
    assert replacement[0] is not None
    with factory() as db:
        assert db.scalars(select(TranslationRevision).where(TranslationRevision.job_id == job_id)).all() == []
    worker.process_claim(factory, *replacement[0])
    assert step_until(factory, job_id) == "completed"
    with factory() as db:
        rows = db.scalars(select(TranslationRevision).where(TranslationRevision.job_id == job_id)).all()
        assert len({(r.unit_id, r.input_fingerprint) for r in rows}) == len(rows)


def test_pause_during_provider_call_discards_output(harness):
    client, factory, book_id, calls, contexts, monkeypatch = harness
    job_id = create(client, book_id)
    original = worker.translate_units
    def pausing(*args):
        response = client.post(f"/translation/jobs/{job_id}/pause")
        assert response.status_code == 200
        return original(*args)
    monkeypatch.setattr(worker, "translate_units", pausing)
    worker.run_once(factory, "worker")
    with factory() as db:
        job = db.get(TranslationJob, job_id)
        assert job.status == "paused" and job.requests_used == 1
        assert db.scalars(select(TranslationRevision).where(TranslationRevision.job_id == job_id)).all() == []


def test_hundreds_of_chapters_have_stable_bounded_units():
    book_id = str(uuid.uuid4())
    source = "".join(f"Chapter {n}\nMara recorded event {n} at Larkhaven.\n"
                     for n in range(1, 301))
    first = chapter_service.segment(source, book_id)
    second = chapter_service.segment(source, book_id)
    assert len(first) == len(second) == 300
    assert [c.id for c, _ in first] == [c.id for c, _ in second]
    assert all(u.source_end - u.source_start <= chapter_service.MAX_UNIT_CHARS
               for _, units in first for u in units)
