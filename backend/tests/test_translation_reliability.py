"""No paid calls: malformed provider output and isolated handoff state tests."""

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models import Book, TranslationJob, TranslationRevision
from app.models.identity import User
from app.models.translation import TranslationAttempt, TranslationFallbackProposal, TranslationProviderSegment, TranslationUsageAccount
from app.services import translation_worker as worker
from app.services.translation import ProviderBatchResult, ProviderOutputError, UnitTranslation, _parse_units
from app.services.translation_handoff import decide
from test_phase_c_worker import harness, create


@pytest.mark.parametrize("raw,code", [
    ("not json", "invalid_json"),
    (json.dumps({"translations": [{"unit_id": "a"}]}), "schema_mismatch"),
    (json.dumps({"translations": []}), "missing_unit_ids"),
    (json.dumps({"translations": [{"unit_id": "b", "translated_text": "v"}]}), "unexpected_unit_ids"),
    (json.dumps({"translations": [{"unit_id": "a", "translated_text": "v"}] * 2}), "duplicate_unit_ids"),
    (json.dumps({"translations": [{"unit_id": "b", "translated_text": "v"},
                                  {"unit_id": "a", "translated_text": "v"}]}), "wrong_unit_order"),
    (json.dumps({"translations": [{"unit_id": "a", "translated_text": " "}]}), "empty_translation"),
])
def test_safe_validation_subtypes(raw, code):
    expected = ["a", "b"] if code == "wrong_unit_order" else ["a"]
    with pytest.raises(ProviderOutputError) as result:
        _parse_units(raw, expected)
    assert result.value.code == code
    assert "translated_text" not in str(result.value)


def test_gemini_failure_proposes_only_after_bounded_retry(harness, monkeypatch):
    client, factory, book_id, _, _, _ = harness
    monkeypatch.setenv("AUTO_FALLBACK_TO_OLLAMA", "0")
    monkeypatch.setenv("TRANSLATION_JOB_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-only-key")
    monkeypatch.setenv("GEMINI_COST_RATE_MICROUSD_PER_MILLION", "1000000")
    job_id = create(client, book_id, max_cost_microusd=500000)
    def unavailable(*args):
        raise HTTPException(503, "Synthetic provider unavailable")
    monkeypatch.setattr(worker, "translate_units", unavailable)
    for n in range(3):
        assert worker.run_once(factory, "test-gemini", job_id) == job_id
        with factory() as db:
            job = db.get(TranslationJob, job_id)
            if n < 2:
                assert job.status == "waiting_retry"
                job.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=5)
                db.commit()
            else:
                assert job.status == "awaiting_fallback_approval"
                proposal = db.scalar(select(TranslationFallbackProposal).where(
                    TranslationFallbackProposal.job_id == job_id))
                assert proposal and proposal.from_provider == "gemini" and proposal.to_provider == "ollama"
                assert job.requests_used == 3 and job.tokens_used > 0
                assert db.scalars(select(TranslationRevision).where(TranslationRevision.job_id == job_id)).all() == []


def test_handoff_owner_fencing_and_duplicate_rejection(harness, monkeypatch):
    client, factory, book_id, _, _, _ = harness
    monkeypatch.setenv("TRANSLATION_JOB_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-only-key")
    monkeypatch.setenv("GEMINI_COST_RATE_MICROUSD_PER_MILLION", "1000000")
    job_id = create(client, book_id, max_cost_microusd=500000)
    with factory() as db:
        owner = User(id=str(uuid.uuid4()), email="handoff-owner@example.test", password_hash="test")
        other = User(id=str(uuid.uuid4()), email="handoff-other@example.test", password_hash="test")
        db.add_all([owner, other])
        book = db.get(Book, book_id)
        book.owner_id = owner.id
        job = db.get(TranslationJob, job_id)
        job.status = "awaiting_fallback_approval"
        job.error_code = "provider_unavailable"
        job.lease_token = "old-worker-token"
        job.lease_expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)
        proposal = TranslationFallbackProposal(id=str(uuid.uuid4()), job_id=job_id,
            execution_generation=0, from_provider="gemini", from_model=job.model,
            to_provider="ollama", to_model="mock-model", source_hash=job.source_hash,
            reason="provider_unavailable", status="pending",
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1))
        db.add(proposal)
        db.commit()
        proposal_id = proposal.id
    with factory() as db:
        db.info["owner_id"] = other.id
        with pytest.raises(HTTPException) as denied:
            decide(db, job_id, proposal_id, "approve", True)
        assert denied.value.status_code == 404
        db.rollback()
    with factory() as db:
        db.info["owner_id"] = owner.id
        job = decide(db, job_id, proposal_id, "approve", True)
        assert (job.provider, job.model, job.execution_generation, job.status) == (
            "ollama", "mock-model", 1, "queued")
        assert db.scalar(select(TranslationProviderSegment).where(
            TranslationProviderSegment.job_id == job_id,
            TranslationProviderSegment.generation == 1))
        assert worker.owns(db, job_id, "old-worker-token") is None
        with pytest.raises(HTTPException) as duplicate:
            decide(db, job_id, proposal_id, "approve", True)
        assert duplicate.value.status_code == 409


def test_ollama_failure_never_offers_gemini_fallback(harness):
    client, factory, book_id, _, _, _ = harness
    job_id = create(client, book_id)
    with factory() as db:
        job = db.get(TranslationJob, job_id)
        assert job.provider == "ollama" and job.provider_policy == "pinned"
        assert db.scalars(select(TranslationFallbackProposal).where(
            TranslationFallbackProposal.job_id == job_id)).all() == []


def test_handoff_keeps_committed_gemini_revisions_and_finishes(harness, monkeypatch):
    client, factory, book_id, _, _, _ = harness
    monkeypatch.setenv("TRANSLATION_JOB_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-only-key")
    monkeypatch.setenv("GEMINI_COST_RATE_MICROUSD_PER_MILLION", "1000000")
    job_id = create(client, book_id, max_cost_microusd=500000, max_batch_units=1)

    def translated(units, language, context, provider, model, cap):
        return ProviderBatchResult(translations=[UnitTranslation(unit_id=key, translated_text="Bản dịch " + source)
            for key, source in units], input_tokens=20, output_tokens=20)

    monkeypatch.setattr(worker, "translate_units", translated)
    for _ in range(10):
        worker.run_once(factory, "gemini-worker", job_id)
        with factory() as db:
            saved = db.scalars(select(TranslationRevision).where(TranslationRevision.job_id == job_id)).all()
            if saved:
                first_id = saved[0].id
                break
    else:
        raise AssertionError("No initial Gemini unit was saved")

    def unavailable(*args):
        raise HTTPException(503, "Synthetic outage")

    monkeypatch.setattr(worker, "translate_units", unavailable)
    for _ in range(12):
        worker.run_once(factory, "gemini-worker", job_id)
        with factory() as db:
            job = db.get(TranslationJob, job_id)
            if job.status == "waiting_retry":
                job.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=5)
                db.commit()
            if job.status == "awaiting_fallback_approval":
                proposal_id = db.scalar(select(TranslationFallbackProposal.id).where(
                    TranslationFallbackProposal.job_id == job_id))
                break
    else:
        raise AssertionError("Gemini failure did not offer fallback")

    with factory() as db:
        owner = User(id=str(uuid.uuid4()), email="continuity@example.test", password_hash="test")
        db.add(owner)
        db.get(Book, book_id).owner_id = owner.id
        db.info["owner_id"] = owner.id
        before_requests = db.get(TranslationJob, job_id).requests_used
        db.commit()
        switched = decide(db, job_id, proposal_id, "approve", True)
        assert switched.provider == "ollama" and switched.requests_used == before_requests

    monkeypatch.setattr(worker, "translate_units", translated)
    for _ in range(150):
        worker.run_once(factory, "ollama-worker", job_id)
        with factory() as db:
            if db.get(TranslationJob, job_id).status == "completed":
                break
    with factory() as db:
        job = db.get(TranslationJob, job_id)
        revisions = db.scalars(select(TranslationRevision).where(
            TranslationRevision.job_id == job_id)).all()
        assert job.status == "completed" and len(revisions) == job.total_units, (job.error_code, job.error_detail, job.requests_used)
        assert next(r for r in revisions if r.id == first_id).provider == "gemini"
        assert any(r.provider == "ollama" for r in revisions)


def test_user_request_budget_is_atomic_and_preserves_first_revision(harness, monkeypatch):
    client, factory, book_id, _, _, _ = harness
    job_id = create(client, book_id)
    monkeypatch.setenv("TRANSLATION_USER_MAX_REQUESTS", "1")
    with factory() as db:
        owner = User(id=str(uuid.uuid4()), email="budget-owner@example.test", password_hash="test")
        db.add(owner)
        db.get(Book, book_id).owner_id = owner.id
        db.commit()
    worker.run_once(factory, "budget-worker", job_id)
    worker.run_once(factory, "budget-worker", job_id)
    with factory() as db:
        job = db.get(TranslationJob, job_id)
        account = db.scalar(select(TranslationUsageAccount).where(TranslationUsageAccount.owner_id == owner.id))
        assert job.status == "failed" and job.error_code == "user_budget_exhausted"
        assert account.requests_reserved == job.requests_used == 1
        assert db.scalar(select(TranslationRevision.id).where(TranslationRevision.job_id == job_id))


def test_pre_request_failure_does_not_retry_without_a_reservation(harness, monkeypatch):
    client, factory, book_id, _, _, _ = harness
    job_id = create(client, book_id)
    monkeypatch.setattr(worker, "load_job_source", lambda *args: (_ for _ in ()).throw(OSError("synthetic read failure")))
    assert worker.run_once(factory, "source-worker", job_id) == job_id
    assert worker.run_once(factory, "source-worker", job_id) is None
    with factory() as db:
        job = db.get(TranslationJob, job_id)
        assert job.status == "failed" and job.requests_used == 0
        assert job.error_code == "timeout_or_connection"


def test_decline_keeps_gemini_and_delays_retry(harness, monkeypatch):
    client, factory, book_id, _, _, _ = harness
    monkeypatch.setenv("TRANSLATION_JOB_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-only-key")
    monkeypatch.setenv("GEMINI_COST_RATE_MICROUSD_PER_MILLION", "1000000")
    job_id = create(client, book_id, max_cost_microusd=500000)
    with factory() as db:
        owner = User(id=str(uuid.uuid4()), email="wait-owner@example.test", password_hash="test")
        db.add(owner)
        db.get(Book, book_id).owner_id = owner.id
        job = db.get(TranslationJob, job_id)
        job.status = "awaiting_fallback_approval"
        job.error_code = "rate_limit"
        proposal = TranslationFallbackProposal(job_id=job_id, execution_generation=0,
            from_provider="gemini", from_model=job.model, to_provider="ollama", to_model="mock-model",
            source_hash=job.source_hash, reason="rate_limit", status="pending",
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1))
        db.add(proposal)
        db.commit()
        db.info["owner_id"] = owner.id
        proposal_id = proposal.id
        before = datetime.now(timezone.utc)
        result = decide(db, job_id, proposal_id, "decline")
        assert result.provider == "gemini" and result.status == "waiting_retry"
        assert result.execution_generation == 1 and result.refresh_generation == 1
        next_attempt = result.next_attempt_at.replace(tzinfo=timezone.utc) if result.next_attempt_at.tzinfo is None else result.next_attempt_at
        assert next_attempt >= before + timedelta(minutes=29)
        assert db.get(TranslationFallbackProposal, proposal_id).status == "declined"


def test_expired_proposal_rejected_without_mutation(harness, monkeypatch):
    client, factory, book_id, _, _, _ = harness
    monkeypatch.setenv("TRANSLATION_JOB_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-only-key")
    monkeypatch.setenv("GEMINI_COST_RATE_MICROUSD_PER_MILLION", "1000000")
    job_id = create(client, book_id, max_cost_microusd=500000)
    with factory() as db:
        owner = User(id=str(uuid.uuid4()), email="expired-owner@example.test", password_hash="test")
        db.add(owner)
        db.get(Book, book_id).owner_id = owner.id
        job = db.get(TranslationJob, job_id)
        job.status = "awaiting_fallback_approval"
        proposal = TranslationFallbackProposal(job_id=job_id, execution_generation=0,
            from_provider="gemini", from_model=job.model, to_provider="ollama", to_model="mock-model",
            source_hash=job.source_hash, reason="provider_unavailable", status="pending",
            expires_at=datetime.now(timezone.utc) - timedelta(minutes=1))
        db.add(proposal)
        db.commit()
        db.info["owner_id"] = owner.id
        with pytest.raises(HTTPException) as rejected:
            decide(db, job_id, proposal.id, "approve", True)
        assert rejected.value.status_code == 409
        db.rollback()
        assert db.get(TranslationJob, job_id).provider == "gemini"
        assert db.get(TranslationFallbackProposal, proposal.id).status == "pending"


def test_auto_fallback_switches_gemini_to_ollama_immediately(harness, monkeypatch):
    client, factory, book_id, _, _, _ = harness
    monkeypatch.setenv("AUTO_FALLBACK_TO_OLLAMA", "1")
    monkeypatch.setenv("TRANSLATION_JOB_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-only-key")
    monkeypatch.setenv("GEMINI_COST_RATE_MICROUSD_PER_MILLION", "1000000")
    monkeypatch.setenv("OLLAMA_FALLBACK_MODEL", "qwen2.5:3b")
    monkeypatch.setattr(worker, "ollama_ready", lambda model=None: True)

    job_id = create(client, book_id, max_cost_microusd=500000)

    def translate_with_gemini_down(units, language, context, provider, model, output_cap):
        if provider == "gemini":
            raise HTTPException(503, "Synthetic provider unavailable")
        return ProviderBatchResult(
            translations=[UnitTranslation(unit_id=key, translated_text="Bản dịch " + source) for key, source in units],
            input_tokens=20,
            output_tokens=20,
        )

    monkeypatch.setattr(worker, "translate_units", translate_with_gemini_down)

    # First attempt fails on Gemini -> switches immediately to Ollama without waiting_retry or failed.
    assert worker.run_once(factory, "test-auto-fallback", job_id) == job_id
    with factory() as db:
        job = db.get(TranslationJob, job_id)
        assert job.provider == "ollama"
        assert job.model == "qwen2.5:3b"
        assert job.status == "queued"
        assert job.error_code == "provider_unavailable"
        assert job.execution_generation == 1
        segments = db.scalars(
            select(TranslationProviderSegment)
            .where(TranslationProviderSegment.job_id == job_id)
            .order_by(TranslationProviderSegment.generation.asc())
        ).all()
        assert [(s.provider, s.reason) for s in segments] == [
            ("gemini", "created"),
            ("ollama", "provider_unavailable"),
        ]

    # Subsequent attempts run immediately on Ollama and complete the job.
    for _ in range(150):
        worker.run_once(factory, "test-auto-fallback", job_id)
        with factory() as db:
            job = db.get(TranslationJob, job_id)
            if job.status == "completed":
                break
    with factory() as db:
        job = db.get(TranslationJob, job_id)
        assert job.status == "completed", (job.error_code, job.error_detail)
        assert job.provider == "ollama"
