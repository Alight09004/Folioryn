import hashlib
import os
import uuid

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (Chapter, SourceUnit, TranslationJob, TranslationRevision,
                        TranslationRun, TranslationStaleUnit, TranslationProposal)
from app.services.chapter_translation import digest, materialize, provider_config, require_book, source_text

PROMPT_VERSION = "phase-c-1"
ACTIVE = {"queued", "running", "waiting_retry", "paused"}


def create_job(db: Session, book_id: str, language: str, request_key: str | None,
               max_requests: int, max_tokens: int, max_cost_microusd: int,
               cost_rate_microusd_per_million: int, max_batch_units: int,
               max_attempts: int) -> TranslationJob:
    if max_batch_units < 1 or max_batch_units > 8 or max_requests < 1 or max_tokens < 1 or max_attempts < 1:
        raise HTTPException(422, "Invalid job limits")
    if (max_requests > int(os.getenv("PHASE_C_HARD_MAX_REQUESTS", "200")) or
            max_tokens > int(os.getenv("PHASE_C_HARD_MAX_TOKENS", "1000000")) or
            max_cost_microusd > int(os.getenv("PHASE_C_HARD_MAX_COST_MICROUSD", "5000000"))):
        raise HTTPException(422, "Job exceeds server budget ceiling")
    provider, model = provider_config()
    if provider == "gemini" and cost_rate_microusd_per_million <= 0:
        raise HTTPException(422, "Gemini jobs require a positive cost rate")
    key = hashlib.sha256(f"{book_id}:{language}:{request_key or uuid.uuid4()}".encode()).hexdigest()
    existing = db.scalar(select(TranslationJob).where(TranslationJob.request_key == key))
    if existing:
        return existing
    chapters = materialize(db, book_id)
    book = require_book(db, book_id)
    if language.strip().lower() in {"vietnamese", "vi"} and book.source_language == "vi":
        raise HTTPException(409, "This book is already in Vietnamese")
    db.commit()
    source_hash = book.normalized_sha256 or digest(source_text(book))
    prior = db.scalars(select(TranslationRun).join(Chapter).where(
        Chapter.book_id == book_id, TranslationRun.target_language == language)).all()
    if any((r.provider, r.model) != (provider, model) for r in prior):
        raise HTTPException(409, "Existing chapter run uses another provider/model")
    active = db.scalar(select(TranslationJob).where(TranslationJob.book_id == book_id,
        TranslationJob.target_language == language, TranslationJob.status.in_(ACTIVE)))
    if active:
        raise HTTPException(409, "An active translation job already exists")
    total = db.scalar(select(func.count(SourceUnit.id)).join(Chapter).where(Chapter.book_id == book_id)) or 0
    if not total:
        raise HTTPException(409, "Book has no translation units")
    job = TranslationJob(book_id=book_id, target_language=language, provider=provider, model=model,
        prompt_version=PROMPT_VERSION, source_hash=source_hash, request_key=key,
        status="queued", desired_state="run", max_attempts=max_attempts,
        max_requests=max_requests, requests_used=0, max_tokens=max_tokens, tokens_used=0,
        max_cost_microusd=max_cost_microusd, cost_used_microusd=0,
        cost_rate_microusd_per_million=cost_rate_microusd_per_million,
        max_batch_units=max_batch_units, total_units=total, completed_units=0,
        stale_units=0, lease_generation=0)
    db.add(job)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Translation job conflicts with an active job") from exc
    return job


def job_progress(db: Session, job: TranslationJob) -> dict:
    total = db.scalar(select(func.count(SourceUnit.id)).join(Chapter).where(Chapter.book_id == job.book_id)) or 0
    done = db.scalar(select(func.count(func.distinct(TranslationRevision.unit_id)))
        .join(SourceUnit).join(Chapter).where(Chapter.book_id == job.book_id,
            TranslationRevision.target_language == job.target_language,
            TranslationRevision.status == "complete")) or 0
    stale = db.scalar(select(func.count(TranslationStaleUnit.id)).where(
        TranslationStaleUnit.job_id == job.id, TranslationStaleUnit.resolved_at.is_(None))) or 0
    return {"id": job.id, "book_id": job.book_id, "target_language": job.target_language,
        "status": job.status, "desired_state": job.desired_state, "provider": job.provider,
        "model": job.model, "completed_units": max(0, done - stale), "total_units": total,
        "stale_units": stale, "requests_used": job.requests_used,
        "max_requests": job.max_requests, "tokens_used": job.tokens_used,
        "max_tokens": job.max_tokens, "cost_used_microusd": job.cost_used_microusd,
        "max_cost_microusd": job.max_cost_microusd, "error_code": job.error_code,
        "lease_expires_at": job.lease_expires_at}


def control_job(db: Session, job: TranslationJob, action: str) -> TranslationJob:
    if action == "pause" and job.status in {"queued", "running", "waiting_retry"}:
        job.desired_state = "pause"
        if job.status != "running":
            job.status = "paused"
    elif action == "cancel" and job.status not in {"completed", "canceled"}:
        job.desired_state = "cancel"
        if job.status != "running":
            job.status = "canceled"
    elif action in {"resume", "retry"} and job.status in {"paused", "failed", "needs_review", "waiting_retry"}:
        if job.error_code == "budget_exhausted":
            raise HTTPException(409, "Job budget is exhausted")
        job.desired_state = "run"
        if job.status == "needs_review":
            job.refresh_generation += 1
        job.status = "queued"
        job.next_attempt_at = None
        job.error_code = None
    else:
        raise HTTPException(409, "Job action is invalid for its current state")
    db.commit()
    return job


def mark_stale(db: Session, book_id: str, language: str | None, from_chapter: int,
               reason: str, commit: bool = True) -> int:
    jobs = db.scalars(select(TranslationJob).where(TranslationJob.book_id == book_id)).all()
    affected = 0
    for job in jobs:
        if language and job.target_language != language or job.status == "canceled":
            continue
        job_affected = 0
        rows = db.execute(select(TranslationRevision, SourceUnit).join(SourceUnit).join(Chapter).where(
            Chapter.book_id == book_id, Chapter.ordinal >= from_chapter,
            TranslationRevision.target_language == job.target_language,
            TranslationRevision.status == "complete")).all()
        for revision, unit in rows:
            latest = db.scalar(select(TranslationRevision).where(
                TranslationRevision.unit_id == unit.id,
                TranslationRevision.target_language == job.target_language,
                TranslationRevision.status == "complete").order_by(TranslationRevision.revision.desc()))
            if latest and latest.provider == "human":
                continue
            stale = db.scalar(select(TranslationStaleUnit).where(
                TranslationStaleUnit.job_id == job.id, TranslationStaleUnit.unit_id == unit.id))
            if stale is None:
                db.add(TranslationStaleUnit(job_id=job.id, unit_id=unit.id, reason=reason))
                affected += 1
                job_affected += 1
            elif stale.resolved_at is not None:
                stale.resolved_at = None
                stale.reason = reason
                affected += 1
                job_affected += 1
        if job_affected:
            proposals = db.scalars(select(TranslationProposal).join(Chapter).where(
                TranslationProposal.job_id == job.id, TranslationProposal.kind == "summary",
                TranslationProposal.status == "suggested", Chapter.ordinal >= from_chapter)).all()
            for proposal in proposals:
                proposal.status = "superseded"
            job.stale_reason = reason
            job.stale_units += job_affected
            if job.status == "running":
                job.desired_state = "pause"
            elif job.status != "canceled":
                job.status = "needs_review"
    if commit:
        db.commit()
    return affected
