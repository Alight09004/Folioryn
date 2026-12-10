"""Owner-approved, one-way provider transition. No external call in a DB transaction."""

import os
import uuid
from datetime import timedelta, timezone
from urllib.request import urlopen, Request
import json

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Book, TranslationJob
from app.models.translation import TranslationFallbackProposal, TranslationProviderSegment

ELIGIBLE = {"rate_limit", "quota_exhausted", "provider_unavailable", "timeout_or_connection"}
AUTO_ELIGIBLE = ELIGIBLE | {"provider_rejected"}


def auto_fallback_enabled() -> bool:
    return os.getenv("AUTO_FALLBACK_TO_OLLAMA", "1").strip().lower() not in {"0", "false", "no", "off"}


def ollama_fallback_model() -> str:
    return os.getenv("OLLAMA_FALLBACK_MODEL", os.getenv("LLM_MODEL", "qwen2.5:3b"))


def _utc(value):
    # SQLite drops timezone information even for timezone-aware columns.
    # PostgreSQL returns aware values; compare both using the same UTC basis.
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def propose(db: Session, job: TranslationJob, reason: str) -> None:
    if job.provider_policy != "gemini_approval" or job.provider != "gemini" or reason not in ELIGIBLE:
        return
    if db.scalar(select(TranslationFallbackProposal.id).where(
            TranslationFallbackProposal.job_id == job.id,
            TranslationFallbackProposal.execution_generation == job.execution_generation)):
        return
    model = os.getenv("OLLAMA_FALLBACK_MODEL", os.getenv("LLM_MODEL", "qwen2.5:3b"))
    db.add(TranslationFallbackProposal(job_id=job.id, execution_generation=job.execution_generation,
        from_provider=job.provider, from_model=job.model, to_provider="ollama", to_model=model,
        source_hash=job.source_hash, reason=reason, status="pending",
        expires_at=db.scalar(select(func.now())) + timedelta(hours=24)))
    job.status = "awaiting_fallback_approval"


def auto_switch_to_ollama(db: Session, job: TranslationJob, reason: str, target_model: str | None = None) -> bool:
    """Automatically switch a failing Gemini job to local Ollama and continue queued execution."""
    if job.provider != "gemini" or reason not in AUTO_ELIGIBLE:
        return False
    now = db.scalar(select(func.now()))
    model = target_model or ollama_fallback_model()
    existing = db.scalar(
        select(TranslationFallbackProposal).where(
            TranslationFallbackProposal.job_id == job.id,
            TranslationFallbackProposal.execution_generation == job.execution_generation,
        )
    )
    if existing is None:
        db.add(
            TranslationFallbackProposal(
                job_id=job.id,
                execution_generation=job.execution_generation,
                from_provider=job.provider,
                from_model=job.model,
                to_provider="ollama",
                to_model=model,
                source_hash=job.source_hash,
                reason=reason,
                status="approved",
                expires_at=now + timedelta(hours=24),
                decided_at=now,
            )
        )
    elif existing.status == "pending":
        existing.status = "approved"
        existing.decided_at = now
    job.lease_token = None
    job.lease_expires_at = None
    job.execution_generation += 1
    job.provider = "ollama"
    job.model = model
    job.status = "queued"
    job.desired_state = "run"
    job.next_attempt_at = None
    job.error_code = reason
    db.add(
        TranslationProviderSegment(
            job_id=job.id,
            generation=job.execution_generation,
            provider=job.provider,
            model=job.model,
            reason=reason,
        )
    )
    return True


def ollama_ready(model: str) -> bool:
    """Local synthetic schema probe; no private source or paid provider call."""
    host = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
    if not (host.startswith("http://127.0.0.1:") or host.startswith("http://localhost:")):
        return False
    try:
        with urlopen(host + "/api/tags", timeout=3) as response:
            models = json.load(response).get("models", [])
        if not any(item.get("name") == model for item in models):
            return False
        show = Request(host + "/api/show", data=json.dumps({"model": model}).encode(),
                       headers={"Content-Type": "application/json"})
        with urlopen(show, timeout=3) as response:
            info = json.load(response).get("model_info", {})
        capacity = [value for key, value in info.items() if key.endswith(".context_length") and isinstance(value, int)]
        if not capacity or max(capacity) < int(os.getenv("OLLAMA_TRANSLATION_NUM_CTX", "4096")):
            return False
        from app.services.translation import translate_units
        result = translate_units([("probe", "Hello, friend.")], "Vietnamese",
            "Keep the unit ID unchanged and translate faithfully.", "ollama", model, 256,
            timeout_seconds=30)
        return len(result.translations) == 1 and bool(result.translations[0].translated_text.strip())
    except (OSError, ValueError, KeyError):
        return False


def decide(db: Session, job_id: str, proposal_id: str, decision: str,
           target_preflight_ok: bool = False) -> TranslationJob:
    if decision not in {"approve", "decline"}:
        raise HTTPException(422, "Invalid fallback decision")
    job = db.scalar(select(TranslationJob).where(TranslationJob.id == job_id).with_for_update())
    if job is None:
        raise HTTPException(404, "Translation job not found")
    from app.core.auth import owned_book
    book = owned_book(db, job.book_id)
    proposal = db.get(TranslationFallbackProposal, proposal_id)
    now = db.scalar(select(func.now()))
    if (proposal is None or proposal.job_id != job.id or proposal.status != "pending" or
            job.status != "awaiting_fallback_approval" or
            (decision == "approve" and _utc(proposal.expires_at) <= _utc(now)) or
            proposal.execution_generation != job.execution_generation or
            proposal.from_provider != job.provider or proposal.from_model != job.model or
            proposal.to_provider != "ollama" or book.status != "ready" or
            (book.normalized_sha256 or job.source_hash) != proposal.source_hash):
        raise HTTPException(409, "Fallback proposal is no longer valid")
    if decision == "approve":
        if not target_preflight_ok:
            raise HTTPException(409, "Local Ollama model is unavailable")
        # Existing workers must fail their token check before accepting an output.
        job.lease_token = None
        job.lease_expires_at = None
        job.execution_generation += 1
        job.provider = proposal.to_provider
        job.model = proposal.to_model
        job.status = "queued"
        job.desired_state = "run"
        db.add(TranslationProviderSegment(job_id=job.id, generation=job.execution_generation,
            provider=job.provider, model=job.model, reason=proposal.reason))
        proposal.status = "approved"
    else:
        job.status = "waiting_retry"
        job.next_attempt_at = max(now + timedelta(minutes=30), job.next_attempt_at or now)
        job.refresh_generation += 1
        job.execution_generation += 1
        db.add(TranslationProviderSegment(job_id=job.id, generation=job.execution_generation,
            provider=job.provider, model=job.model, reason="wait_for_gemini"))
        proposal.status = "declined"
    proposal.decided_at = now
    db.commit()
    return job
