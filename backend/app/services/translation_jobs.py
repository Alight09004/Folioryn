import hashlib
import os
import uuid

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (Book, Chapter, SourceUnit, TranslationJob, TranslationRevision,
                        TranslationRun, TranslationStaleUnit, TranslationProposal)
from app.models.translation import TranslationProviderSegment, TranslationFallbackProposal, TranslationAttempt
from app.services.chapter_translation import digest, materialize, provider_config, require_book, source_text

PROMPT_VERSION = "phase-c-1"
ACTIVE = {"queued", "running", "waiting_retry", "paused", "awaiting_fallback_approval"}


def create_job(db: Session, book_id: str, language: str, request_key: str | None,
               max_requests: int, max_tokens: int, max_cost_microusd: int,
               cost_rate_microusd_per_million: int, max_batch_units: int,
               max_attempts: int, style_instructions: str = "") -> TranslationJob:
    if max_batch_units < 1 or max_batch_units > 8 or max_requests < 1 or max_tokens < 1 or max_attempts < 1:
        raise HTTPException(422, "Invalid job limits")
    if len(style_instructions) > 500:
        raise HTTPException(422, "Style instructions are too long")
    if (max_requests > int(os.getenv("PHASE_C_HARD_MAX_REQUESTS", "200")) or
            max_tokens > int(os.getenv("PHASE_C_HARD_MAX_TOKENS", "1000000")) or
            max_cost_microusd > int(os.getenv("PHASE_C_HARD_MAX_COST_MICROUSD", "5000000"))):
        raise HTTPException(422, "Job exceeds server budget ceiling")
    provider, model = provider_config(for_job=True)
    if provider == "gemini" and not os.getenv("GEMINI_API_KEY"):
        raise HTTPException(503, "Gemini translation is not configured")
    if provider == "gemini" and cost_rate_microusd_per_million <= 0:
        raise HTTPException(503, "Gemini translation pricing is not configured")
    if provider == "gemini" and max_cost_microusd <= 0:
        raise HTTPException(422, "Gemini jobs require a spending limit")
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
        Chapter.book_id == book_id, Chapter.canonical_version == book.canonical_version,
        TranslationRun.target_language == language)).all()
    # Historic run provenance is immutable; a new job may consume compatible
    # completed units from a prior provider without changing their attribution.
    active = db.scalar(select(TranslationJob).where(TranslationJob.book_id == book_id,
        TranslationJob.target_language == language, TranslationJob.status.in_(ACTIVE)))
    if active:
        raise HTTPException(409, "An active translation job already exists")
    total = db.scalar(select(func.count(SourceUnit.id)).join(Chapter).where(
        Chapter.book_id == book_id, Chapter.canonical_version == book.canonical_version,
        SourceUnit.translate_default.is_(True))) or 0
    if not total:
        # Recover books whose prose sections were misclassified as front_matter.
        prose_units = db.scalars(select(SourceUnit).join(Chapter).where(
            Chapter.book_id == book_id, Chapter.canonical_version == book.canonical_version,
            SourceUnit.document_role.notin_(("page_label", "contents")))).all()
        if prose_units:
            chapter_ids = {u.chapter_id for u in prose_units}
            for u in prose_units:
                u.translate_default = True
            for ch in db.scalars(select(Chapter).where(Chapter.id.in_(chapter_ids))).all():
                ch.translate_default = True
            total = len(prose_units)
    if not total:
        raise HTTPException(409, "Book has no translation units")
    job = TranslationJob(id=str(uuid.uuid4()), book_id=book_id, target_language=language, provider=provider, model=model,
        prompt_version=PROMPT_VERSION, source_hash=source_hash,
        source_version=book.canonical_version, request_key=key,
        status="queued", desired_state="run", max_attempts=max_attempts,
        max_requests=max_requests, requests_used=0, max_tokens=max_tokens, tokens_used=0,
        max_cost_microusd=max_cost_microusd, cost_used_microusd=0,
        cost_rate_microusd_per_million=cost_rate_microusd_per_million,
        max_batch_units=max_batch_units, total_units=total, completed_units=0,
        stale_units=0, lease_generation=0,
        provider_policy="gemini_approval" if provider == "gemini" else "pinned",
        execution_generation=0, style_instructions=style_instructions.strip())
    db.add(job)
    db.add(TranslationProviderSegment(job_id=job.id, generation=0,
        provider=provider, model=model, reason="created"))
    try:
        # Serialize job creation with source activation. The earlier source
        # read happens before provider checks and cannot be trusted here.
        locked_book = db.scalar(select(Book).where(Book.id == book_id).with_for_update())
        if not locked_book or locked_book.canonical_version != job.source_version or (
                locked_book.normalized_sha256 and locked_book.normalized_sha256 != source_hash):
            db.rollback()
            raise HTTPException(409, "Book source changed while creating the translation job")
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Translation job conflicts with an active job") from exc
    return job


def job_progress(db: Session, job: TranslationJob) -> dict:
    from app.models import Book, SourceVersion
    book = db.get(Book, job.book_id)
    version = job.source_version
    if version is None:
        matches = db.scalars(select(SourceVersion.canonical_version).where(
            SourceVersion.book_id == job.book_id,
            SourceVersion.normalized_sha256 == job.source_hash)).all()
        version = (matches[0] if len(matches) == 1 else None) if matches else (
            book.canonical_version if book and (
                not book.normalized_sha256 or book.normalized_sha256 == job.source_hash) else None)
    total = db.scalar(select(func.count(SourceUnit.id)).join(Chapter).where(
        Chapter.book_id == job.book_id, Chapter.canonical_version == version,
        SourceUnit.translate_default.is_(True))) or 0
    done = db.scalar(select(func.count(func.distinct(TranslationRevision.unit_id)))
        .join(SourceUnit).join(Chapter).where(Chapter.book_id == job.book_id,
            Chapter.canonical_version == version, SourceUnit.translate_default.is_(True),
            TranslationRevision.target_language == job.target_language,
            TranslationRevision.status == "complete")) or 0
    stale = db.scalar(select(func.count(TranslationStaleUnit.id)).where(
        TranslationStaleUnit.job_id == job.id, TranslationStaleUnit.resolved_at.is_(None))) or 0
    attempts = db.scalars(select(TranslationAttempt).where(TranslationAttempt.job_id == job.id)).all()
    reported = sum(a.actual_tokens for a in attempts if a.actual_tokens is not None)
    unknown = sum(a.reserved_tokens for a in attempts if a.actual_tokens is None)
    proposal = db.scalar(select(TranslationFallbackProposal).where(
        TranslationFallbackProposal.job_id == job.id,
        TranslationFallbackProposal.status == "pending").order_by(TranslationFallbackProposal.created_at.desc())) if job.status == "awaiting_fallback_approval" else None
    segments = db.scalars(select(TranslationProviderSegment).where(
        TranslationProviderSegment.job_id == job.id).order_by(TranslationProviderSegment.generation)).all()
    return {"id": job.id, "book_id": job.book_id, "target_language": job.target_language,
        "status": job.status, "desired_state": job.desired_state, "provider": job.provider,
        "model": job.model, "completed_units": max(0, done - stale), "total_units": total,
        "stale_units": stale, "requests_used": job.requests_used,
        "max_requests": job.max_requests, "tokens_used": job.tokens_used,
        "max_tokens": job.max_tokens, "cost_used_microusd": job.cost_used_microusd,
        "max_cost_microusd": job.max_cost_microusd, "error_code": job.error_code,
        "lease_expires_at": job.lease_expires_at, "error_detail": job.error_detail,
        "retry_eligible": job.status == "failed" and job.manual_retries < 2 and
            job.requests_used < job.max_requests and job.tokens_used < job.max_tokens and
            job.error_code not in {"budget_exhausted", "user_budget_exhausted", "source_changed",
                "job_configuration", "provider_rejected", "provider_auth"},
        "next_attempt_at": job.next_attempt_at,
        "reported_tokens": reported, "unknown_reserved_tokens": unknown,
        "remaining_requests": max(0, job.max_requests - job.requests_used),
        "remaining_tokens": max(0, job.max_tokens - job.tokens_used),
        "fallback_proposal": {"id": proposal.id, "provider": proposal.to_provider,
            "model": proposal.to_model, "expires_at": proposal.expires_at} if proposal else None,
        "provider_history": [{"provider": s.provider, "model": s.model} for s in segments]}


def control_job(db: Session, job: TranslationJob, action: str) -> TranslationJob:
    from app.models import Book, SourceVersion
    book = db.get(Book, job.book_id)
    ambiguous_legacy = False
    if action in {"resume", "retry"} and book and book.normalized_storage_key and job.source_version is None:
        matches = db.scalars(select(SourceVersion.canonical_version).where(
            SourceVersion.book_id == job.book_id,
            SourceVersion.normalized_sha256 == job.source_hash)).all()
        ambiguous_legacy = len(matches) > 1 or (len(matches) == 1 and matches[0] != book.canonical_version)
    if action in {"resume", "retry"} and book and (
            ambiguous_legacy or
            job.source_version and book.canonical_version != job.source_version or
            book.normalized_sha256 and book.normalized_sha256 != job.source_hash):
        raise HTTPException(409, "This job belongs to a historical source version")
    if action == "pause" and job.status in {"queued", "running", "waiting_retry"}:
        job.desired_state = "pause"
        if job.status != "running":
            job.status = "paused"
    elif action == "cancel" and job.status not in {"completed", "canceled"}:
        job.desired_state = "cancel"
        if job.status != "running":
            job.status = "canceled"
    elif action in {"resume", "retry"} and job.status in {"paused", "failed", "needs_review", "waiting_retry"}:
        if job.error_code in {"budget_exhausted", "user_budget_exhausted"}:
            raise HTTPException(409, "Job budget is exhausted")
        job.desired_state = "run"
        if job.status == "needs_review":
            job.refresh_generation += 1
        if action == "retry" and job.status == "failed":
            if job.manual_retries >= 2 or job.requests_used >= job.max_requests or job.tokens_used >= job.max_tokens:
                raise HTTPException(409, "Manual retry limit or job budget reached")
            job.manual_retries += 1
            job.refresh_generation += 1
        job.status = "queued"
        job.next_attempt_at = None
        job.error_code = None
        job.error_detail = None
    else:
        raise HTTPException(409, "Job action is invalid for its current state")
    db.commit()
    return job


def mark_stale(db: Session, book_id: str, language: str | None, from_chapter: int,
               reason: str, commit: bool = True) -> int:
    book = db.get(Book, book_id)
    jobs = db.scalars(select(TranslationJob).where(TranslationJob.book_id == book_id)).all()
    affected = 0
    for job in jobs:
        if language and job.target_language != language or job.status == "canceled":
            continue
        if book and (job.source_version and job.source_version != book.canonical_version or
                     book.normalized_sha256 and job.source_hash != book.normalized_sha256):
            continue
        job_affected = 0
        rows = db.execute(select(TranslationRevision, SourceUnit).join(SourceUnit).join(Chapter).where(
            Chapter.book_id == book_id, Chapter.canonical_version == (book.canonical_version if book else None),
            Chapter.ordinal >= from_chapter,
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
