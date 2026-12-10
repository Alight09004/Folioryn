import hashlib
import json
import math
import os
import random
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.models import (Book, Chapter, SourceUnit, TranslationAttempt, TranslationJob,
                        TranslationProposal, TranslationRevision, TranslationRun, TranslationStaleUnit)
from app.models.translation import TranslationUsageAccount
from app.services.translation_handoff import (
    AUTO_ELIGIBLE,
    auto_fallback_enabled,
    auto_switch_to_ollama,
    ollama_fallback_model,
    ollama_ready,
    propose,
)
from app.services.chapter_translation import MAX_CONTEXT_CHARS, digest, memory_for, source_text
from app.services.source_access import chapter_text
from app.services.translation import ProviderOutputError, generate_recap, translate_units

LEASE_SECONDS = 90
HEARTBEAT_SECONDS = 15
MAX_BATCH_CHARS = 5000
SOURCE_CACHE_TTL_SECONDS = 60
_source_cache: OrderedDict[tuple[str, str], tuple[float, str]] = OrderedDict()


class SourceChangedError(Exception):
    pass


class JobConfigurationError(Exception):
    pass


def load_job_source(book: Book, expected_hash: str) -> str:
    key = (book.storage_key, expected_hash)
    cached = _source_cache.get(key)
    if cached and time.monotonic() - cached[0] < SOURCE_CACHE_TTL_SECONDS:
        _source_cache.move_to_end(key)
        return cached[1]
    source = source_text(book)
    if digest(source) != expected_hash:
        raise SourceChangedError()
    _source_cache[key] = (time.monotonic(), source)
    _source_cache.move_to_end(key)
    while len(_source_cache) > 2:
        _source_cache.popitem(last=False)
    return source


def db_now(db: Session) -> datetime:
    return db.scalar(select(func.now()))


def claim(factory: sessionmaker, owner: str, job_id: str | None = None) -> tuple[str, str] | None:
    with factory() as db:
        eligible = or_(
            and_(TranslationJob.status.in_(("queued", "waiting_retry")),
                 or_(TranslationJob.next_attempt_at.is_(None), TranslationJob.next_attempt_at <= func.now())),
            and_(TranslationJob.status == "running", TranslationJob.lease_expires_at < func.now()),
        )
        filters = (eligible, TranslationJob.id == job_id) if job_id else (eligible,)
        job = db.scalar(select(TranslationJob).where(*filters)
                        .order_by(TranslationJob.created_at, TranslationJob.id)
                        .with_for_update(skip_locked=True).limit(1))
        if job is None:
            return None
        now = db_now(db)
        for attempt in db.scalars(select(TranslationAttempt).where(
                TranslationAttempt.job_id == job.id, TranslationAttempt.status == "reserved")).all():
            attempt.status = "abandoned"
            attempt.error_code = "lease_expired"
            attempt.finished_at = now
        token = str(uuid.uuid4())
        job.lease_owner = owner
        job.lease_token = token
        job.lease_generation += 1
        job.lease_expires_at = now + timedelta(seconds=LEASE_SECONDS)
        job.status = "running"
        job.next_attempt_at = None
        db.commit()
        return job.id, token


def owns(db: Session, job_id: str, token: str) -> TranslationJob | None:
    job = db.scalar(select(TranslationJob).where(TranslationJob.id == job_id).with_for_update())
    if job is None or job.lease_token != token or job.lease_expires_at is None:
        return None
    if job.lease_expires_at <= db_now(db):
        return None
    return job


@contextmanager
def heartbeat(factory: sessionmaker, job_id: str, token: str):
    stop = threading.Event()
    def renew():
        while not stop.wait(HEARTBEAT_SECONDS):
            try:
                with factory() as db:
                    job = owns(db, job_id, token)
                    if job is None:
                        return
                    job.lease_expires_at = db_now(db) + timedelta(seconds=LEASE_SECONDS)
                    db.commit()
            except Exception:
                # The post-call fencing check still prevents a stale result.
                return
    thread = threading.Thread(target=renew, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=1)


def _estimate(chars: int, outputs: int) -> int:
    # Conservative token reservation, including the maximum output allocation.
    return math.ceil(chars / 2) + outputs


def _context_limit(provider: str) -> int:
    return int(os.getenv("OLLAMA_TRANSLATION_NUM_CTX", "4096")) if provider == "ollama" else int(
        os.getenv("GEMINI_TRANSLATION_CONTEXT_TOKENS", "8192"))


def _cost(tokens: int, rate: int) -> int:
    return math.ceil(tokens * rate / 1_000_000)


def _charge_owner_excess(db: Session, job: TranslationJob, attempt: TranslationAttempt,
                         excess: int, provider: str) -> bool:
    book = db.get(Book, job.book_id)
    if not book.owner_id or excess <= 0:
        return False
    period = attempt.created_at.strftime("%Y-%m")
    account = db.scalar(select(TranslationUsageAccount).where(
        TranslationUsageAccount.owner_id == book.owner_id,
        TranslationUsageAccount.period == period).with_for_update())
    if account:
        account.tokens_reserved += excess
        account.cost_reserved_microusd += _cost(excess,
            job.cost_rate_microusd_per_million if provider == "gemini" else 0)
        return (account.tokens_reserved > int(os.getenv("TRANSLATION_USER_MAX_TOKENS", "1000000")) or
                account.cost_reserved_microusd > int(os.getenv("TRANSLATION_USER_MAX_COST_MICROUSD", "5000000")))
    return False


def reserve(db: Session, job_id: str, token: str, unit_ids: list[str], estimated: int,
            output_cap: int = 0) -> TranslationAttempt | None:
    job = owns(db, job_id, token)
    if job is None or job.desired_state != "run":
        db.rollback()
        return None
    cost = _cost(estimated, job.cost_rate_microusd_per_million if job.provider == "gemini" else 0)
    if (job.requests_used + 1 > job.max_requests or job.tokens_used + estimated > job.max_tokens or
            job.cost_used_microusd + cost > job.max_cost_microusd):
        job.status = "failed"
        job.error_code = "budget_exhausted"
        job.lease_token = None
        db.commit()
        return None
    key = json.dumps(unit_ids, separators=(",", ":"))
    attempts = db.scalars(select(TranslationAttempt).where(TranslationAttempt.job_id == job_id)).all()
    matching = [x for x in attempts if set(json.loads(x.unit_ids)) & set(unit_ids)]
    retry_count = 1 + sum(1 for x in matching if x.refresh_generation == job.refresh_generation
                          and x.execution_generation == job.execution_generation)
    attempt_no = 1 + max((x.attempt_number for x in matching if x.unit_ids == key), default=0)
    if retry_count > job.max_attempts:
        job.status = "failed"
        job.error_code = "retry_limit"
        job.lease_token = None
        db.commit()
        return None
    book = db.get(Book, job.book_id)
    if book.owner_id:
        period = db_now(db).strftime("%Y-%m")
        # Works on PostgreSQL and SQLite. Unique(owner_id, period) serializes
        # simultaneous reservations by different jobs for the same user.
        from sqlalchemy import text
        db.execute(text("INSERT INTO translation_usage_accounts "
            "(id, owner_id, period, requests_reserved, tokens_reserved, cost_reserved_microusd) "
            "VALUES (:id, :owner, :period, 0, 0, 0) ON CONFLICT (owner_id, period) DO NOTHING"),
            {"id": str(uuid.uuid4()), "owner": book.owner_id, "period": period})
        account = db.scalar(select(TranslationUsageAccount).where(
            TranslationUsageAccount.owner_id == book.owner_id,
            TranslationUsageAccount.period == period).with_for_update())
        if (account.requests_reserved + 1 > int(os.getenv("TRANSLATION_USER_MAX_REQUESTS", "500")) or
                account.tokens_reserved + estimated > int(os.getenv("TRANSLATION_USER_MAX_TOKENS", "1000000")) or
                account.cost_reserved_microusd + cost > int(os.getenv("TRANSLATION_USER_MAX_COST_MICROUSD", "5000000"))):
            job.status = "failed"
            job.error_code = "user_budget_exhausted"
            job.lease_token = None
            db.commit()
            return None
        account.requests_reserved += 1
        account.tokens_reserved += estimated
        account.cost_reserved_microusd += cost
    attempt = TranslationAttempt(job_id=job_id, unit_ids=key, attempt_number=attempt_no,
        refresh_generation=job.refresh_generation, retry_count=retry_count,
        status="reserved", reserved_tokens=estimated, provider=job.provider, model=job.model,
        execution_generation=job.execution_generation,
        estimated_input_tokens=max(0, estimated - output_cap),
        estimated_output_tokens=output_cap)
    db.add(attempt)
    job.requests_used += 1
    job.tokens_used += estimated
    job.cost_used_microusd += cost
    db.commit()  # The reservation survives a timeout or worker crash.
    return attempt


def _classify(exc: Exception) -> tuple[str, bool]:
    from fastapi import HTTPException
    from pydantic import ValidationError
    if isinstance(exc, SourceChangedError):
        return "source_changed", False
    if isinstance(exc, JobConfigurationError):
        return "job_configuration", False
    if isinstance(exc, ProviderOutputError):
        return "invalid_output", True
    status = getattr(exc, "status_code", getattr(exc, "code", None))
    if isinstance(status, int):
        if status == 429:
            return "rate_limit", True
        if status in (502, 503, 504):
            return "provider_unavailable", True
        if status in (401, 403):
            return "provider_auth", False
        if status in (400, 404, 413, 422):
            if any(marker in str(exc).lower() for marker in ("context length", "context window", "too many tokens")):
                return "context_window", False
            return "provider_rejected", False
    if isinstance(exc, (ValueError, ValidationError)):
        return "invalid_output", True
    if isinstance(exc, HTTPException):
        if exc.status_code == 429:
            return "rate_limit", True
        if exc.status_code in (502, 503, 504):
            return "provider_unavailable", True
        return "provider_rejected", False
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return "timeout_or_connection", True
    return "provider_error", True


def _retry_delay(exc: Exception, retry_count: int) -> float:
    base = min(300, 2 ** min(retry_count, 8)) + random.uniform(0, 1)
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    hint = headers.get("Retry-After") if headers is not None else getattr(exc, "retry_after", None)
    try:
        return max(base, min(3600, float(hint))) if hint is not None else base
    except (TypeError, ValueError):
        return base


def fail_attempt(factory: sessionmaker, job_id: str, token: str, attempt_id: str,
                 exc: Exception, batch_size: int) -> None:
    from fastapi import HTTPException
    code, retryable = _classify(exc)
    if batch_size > 1 and isinstance(exc, HTTPException) and exc.status_code in (400, 413, 422):
        code, retryable = "batch_incompatible", True
    fallback_model = ollama_fallback_model()
    can_auto_fallback = auto_fallback_enabled() and code in AUTO_ELIGIBLE and ollama_ready(fallback_model)
    with factory() as db:
        job = owns(db, job_id, token)
        if job is None:
            db.rollback()
            return
        attempt = db.get(TranslationAttempt, attempt_id)
        attempt.status = "failed"
        attempt.error_code = code
        attempt.error_detail = exc.code if isinstance(exc, ProviderOutputError) else None
        attempt.finished_at = db_now(db)
        job.error_detail = attempt.error_detail
        if job.provider == "gemini" and can_auto_fallback and auto_switch_to_ollama(
            db, job, code, target_model=fallback_model
        ):
            db.commit()
            return
        if code in {"invalid_output", "batch_incompatible"} and batch_size > 1:
            job.max_batch_units = max(1, batch_size // 2)
            job.status = "queued"
        elif retryable and attempt.retry_count < job.max_attempts:
            delay = _retry_delay(exc, attempt.retry_count)
            job.status = "waiting_retry"
            job.next_attempt_at = db_now(db) + timedelta(seconds=delay)
        else:
            job.status = "failed"
            if code == "rate_limit":
                job.next_attempt_at = db_now(db) + timedelta(seconds=_retry_delay(exc, attempt.retry_count))
        job.error_code = code
        if job.status == "failed":
            propose(db, job, code)
        job.lease_token = None
        job.lease_expires_at = None
        db.commit()


def _latest(db: Session, unit_id: str, language: str) -> TranslationRevision | None:
    return db.scalar(select(TranslationRevision).where(
        TranslationRevision.unit_id == unit_id, TranslationRevision.target_language == language,
        TranslationRevision.status == "complete").order_by(TranslationRevision.revision.desc()))


def _stale(db: Session, job_id: str, unit_id: str) -> TranslationStaleUnit | None:
    return db.scalar(select(TranslationStaleUnit).where(
        TranslationStaleUnit.job_id == job_id, TranslationStaleUnit.unit_id == unit_id,
        TranslationStaleUnit.resolved_at.is_(None)))


def fingerprint(job: TranslationJob, unit: SourceUnit, snapshot: dict) -> str:
    raw = json.dumps({"source_hash": unit.source_hash, "memory": snapshot,
        "language": job.target_language, "provider": job.provider, "model": job.model,
        "prompt": job.prompt_version}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def _plan_unit(db: Session, job: TranslationJob, chapter: Chapter, unit: SourceUnit,
               text: str, refresh: bool = False, base: int = 0):
    source = text[unit.source_start - base:unit.source_end - base]
    if digest(source) != unit.source_hash:
        raise SourceChangedError()
    lines, snapshot, locked = memory_for(db, job.book_id, chapter.ordinal, source,
                                          job.target_language, safe_context=True)
    context = "\n".join(lines)
    if job.style_instructions:
        style = job.style_instructions[:500]
        context = "BOOK STYLE (user instruction): " + style + "\n" + context
        snapshot["style_hash"] = digest(style)
    previous = db.scalar(select(SourceUnit).where(SourceUnit.chapter_id == chapter.id,
        SourceUnit.ordinal == unit.ordinal - 1))
    if previous:
        revision = _latest(db, previous.id, job.target_language)
        if revision and revision.source_hash == previous.source_hash:
            prior_text = text[previous.source_start - base:previous.source_end - base][-300:]
            continuity = "\nPREVIOUS SOURCE: " + prior_text + "\nPREVIOUS TRANSLATION: " + revision.translated_text[-500:]
            if len(context) + len(continuity) <= MAX_CONTEXT_CHARS:
                context += continuity
                snapshot["previous_translation"] = {"revision_id": revision.id,
                    "source_hash": previous.source_hash}
    if len(context) > MAX_CONTEXT_CHARS:
        raise JobConfigurationError()
    fp = fingerprint(job, unit, snapshot)
    if refresh:
        fp = hashlib.sha256(f"{fp}:refresh:{job.refresh_generation}".encode()).hexdigest()
    return source, context, snapshot, locked, fp


def _run_for_chapter(db: Session, job: TranslationJob, chapter: Chapter) -> TranslationRun:
    run = db.scalar(select(TranslationRun).where(TranslationRun.chapter_id == chapter.id,
        TranslationRun.target_language == job.target_language))
    if run is None:
        run = TranslationRun(chapter_id=chapter.id, target_language=job.target_language,
                             provider=job.provider, model=job.model, status="pending")
        db.add(run)
        db.commit()
    # Keep the original run provenance; each revision and provider segment
    # records the actual machine that produced subsequent output.
    return run


def _finish_step(db: Session, job: TranslationJob) -> None:
    if job.desired_state == "cancel":
        job.status = "canceled"
    elif job.desired_state == "pause":
        job.status = "paused"
    else:
        job.status = "queued"
    job.lease_token = None
    job.lease_expires_at = None


def process_translation(factory: sessionmaker, job_id: str, token: str, chapter_id: str,
                        planned: list[tuple[SourceUnit, str, str, dict, list, str]]) -> None:
    # Adjacent units share a context only when it is identical. This prevents
    # mixing chapter or temporal memory boundaries in one provider request.
    first_context = planned[0][2]
    with factory() as db:
        selected = db.get(TranslationJob, job_id)
        context_limit = _context_limit(selected.provider)
    batch = []
    chars = len(first_context)
    output_cap = 0
    for item in planned:
        unit_output = max(512, math.ceil(len(item[1]) / 2) + 128)
        if batch and (item[2] != first_context or chars + len(item[1]) > MAX_BATCH_CHARS or
                      _estimate(chars + len(item[1]), output_cap + unit_output) > context_limit):
            break
        if _estimate(chars + len(item[1]), output_cap + unit_output) > context_limit:
            raise JobConfigurationError()
        batch.append(item)
        chars += len(item[1])
        output_cap += unit_output
    unit_ids = [item[0].id for item in batch]
    estimated = _estimate(chars, output_cap)
    with factory() as db:
        attempt = reserve(db, job_id, token, unit_ids, estimated, output_cap)
        if attempt is None:
            return
        attempt_id = attempt.id
        job = db.get(TranslationJob, job_id)
        provider, model, language = job.provider, job.model, job.target_language
    try:
        with heartbeat(factory, job_id, token):
            result = translate_units([(u.id, source) for u, source, *_ in batch],
                language, first_context, provider, model, output_cap)
        if [x.unit_id for x in result.translations] != unit_ids or any(
                not x.translated_text.strip() for x in result.translations):
            raise ProviderOutputError("wrong_unit_order")
    except Exception as exc:
        fail_attempt(factory, job_id, token, attempt_id, exc, len(batch))
        return
    with factory() as db:
        job = owns(db, job_id, token)
        if job is None:
            db.rollback()  # The stale worker's output is discarded.
            return
        attempt = db.get(TranslationAttempt, attempt_id)
        if attempt.execution_generation != job.execution_generation:
            db.rollback()
            return
        if job.desired_state != "run":
            attempt.status = "discarded"
            attempt.finished_at = db_now(db)
            _finish_step(db, job)
            db.commit()
            return
        actual = (result.input_tokens or 0) + (result.output_tokens or 0)
        attempt.actual_tokens = actual if result.input_tokens is not None and result.output_tokens is not None else None
        attempt.finished_at = db_now(db)
        attempt.status = "complete"
        # Reservations are never refunded; excess reported usage is charged.
        owner_over_budget = False
        if actual > attempt.reserved_tokens:
            excess = actual - attempt.reserved_tokens
            job.tokens_used += excess
            job.cost_used_microusd += _cost(excess, job.cost_rate_microusd_per_million if provider == "gemini" else 0)
            owner_over_budget = _charge_owner_excess(db, job, attempt, excess, provider)
        over_budget = job.tokens_used > job.max_tokens or job.cost_used_microusd > job.max_cost_microusd
        run = _run_for_chapter(db, job, db.get(Chapter, chapter_id))
        invalid = False
        for item, output in zip(batch, result.translations):
            unit, source, _, snapshot, locked, fp = item
            if any(term.translation.casefold() not in output.translated_text.casefold() for term in locked):
                invalid = True
                attempt.error_detail = "locked_term_missing"
                continue
            # Extreme length ratios are a review signal, not proof of fidelity.
            # Preserve valid siblings in a batch and retry this unit alone.
            source_length = len(source.strip())
            translated_length = len(output.translated_text.strip())
            if source_length >= 120 and (translated_length < source_length * 0.15 or
                                          translated_length > source_length * 4):
                invalid = True
                attempt.error_detail = "suspicious_length"
                continue
            prior = _latest(db, unit.id, language)
            if prior and prior.provider == "human":
                continue
            if db.scalar(select(TranslationRevision.id).where(
                    TranslationRevision.unit_id == unit.id,
                    TranslationRevision.target_language == language,
                    TranslationRevision.input_fingerprint == fp)):
                continue
            db.add(TranslationRevision(unit_id=unit.id, run_id=run.id, job_id=job.id,
                target_language=language, revision=(prior.revision + 1 if prior else 1),
                translated_text=output.translated_text.strip(), source_hash=unit.source_hash,
                memory_snapshot=json.dumps(snapshot, ensure_ascii=False, sort_keys=True),
                input_fingerprint=fp, provider=provider, model=model, status="complete"))
            stale = _stale(db, job.id, unit.id)
            if stale:
                stale.resolved_at = db_now(db)
        run.status = "partial" if invalid else "running"
        if invalid:
            attempt.status = "partial"
            attempt.error_code = "validation_failed"
            job.error_code = "validation_failed"
            job.error_detail = attempt.error_detail
            job.max_batch_units = max(1, len(batch) // 2)
        _finish_step(db, job)
        if over_budget or owner_over_budget:
            job.status = "failed"
            job.error_code = "user_budget_exhausted" if owner_over_budget else "budget_exhausted"
        try:
            db.commit()
        except IntegrityError:
            db.rollback()  # Next claim reconciles persisted input fingerprints.


def process_recap(factory: sessionmaker, job_id: str, token: str, chapter: Chapter,
                  units: list[SourceUnit], done_count: int, prior: TranslationProposal | None) -> None:
    covered = json.loads(prior.payload).get("covered_count", 0) if prior else 0
    new_units = units[covered:done_count]
    with factory() as db:
        job = db.get(TranslationJob, job_id)
        translated = [(u.id, _latest(db, u.id, job.target_language).translated_text)
                      for u in new_units]
    previous_summary = json.loads(prior.payload).get("summary", "") if prior else ""
    # Bound each recap call; if more units were completed, summarize in steps.
    segment = []
    for passage in translated[:8]:
        candidate = segment + [passage]
        if segment and _estimate(len(previous_summary) + sum(len(x[1]) for x in candidate), 1024) > _context_limit(job.provider):
            break
        segment = candidate
    if not segment or _estimate(len(previous_summary) + sum(len(x[1]) for x in segment), 1024) > _context_limit(job.provider):
        raise JobConfigurationError()
    estimated = _estimate(len(previous_summary) + sum(len(x[1]) for x in segment), 1024)
    with factory() as db:
        attempt = reserve(db, job_id, token, ["recap:" + u for u, _ in segment], estimated, 1024)
        if attempt is None:
            return
        attempt_id = attempt.id
        job = db.get(TranslationJob, job_id)
        provider, model = job.provider, job.model
    try:
        with heartbeat(factory, job_id, token):
            result = generate_recap(segment, previous_summary, provider, model)
    except Exception as exc:
        fail_attempt(factory, job_id, token, attempt_id, exc, len(segment))
        return
    with factory() as db:
        job = owns(db, job_id, token)
        if job is None:
            db.rollback()
            return
        attempt = db.get(TranslationAttempt, attempt_id)
        if attempt.execution_generation != job.execution_generation:
            db.rollback()
            return
        if job.desired_state != "run":
            attempt.status = "discarded"
            attempt.finished_at = db_now(db)
            _finish_step(db, job)
            db.commit()
            return
        attempt.status = "complete"
        attempt.finished_at = db_now(db)
        actual = (result.input_tokens or 0) + (result.output_tokens or 0)
        attempt.actual_tokens = actual if result.input_tokens is not None and result.output_tokens is not None else None
        owner_over_budget = False
        if actual > estimated:
            job.tokens_used += actual - estimated
            job.cost_used_microusd += _cost(actual - estimated, job.cost_rate_microusd_per_million if provider == "gemini" else 0)
            owner_over_budget = _charge_owner_excess(db, job, attempt, actual - estimated, provider)
        over_budget = job.tokens_used > job.max_tokens or job.cost_used_microusd > job.max_cost_microusd
        new_covered = covered + len(segment)
        proposal = TranslationProposal(job_id=job.id, chapter_id=chapter.id, kind="summary",
            payload=json.dumps({"summary": result.summary[:1000], "covered_count": new_covered,
                                "previous_summary_id": prior.id if prior else None}, ensure_ascii=False),
            source_unit_ids=json.dumps(result.source_unit_ids), status="suggested",
            provider=provider, model=model, prompt_version=job.prompt_version,
            source_max_chapter=chapter.ordinal, sequence=new_covered)
        db.add(proposal)
        for suggestion in result.suggestions:
            db.add(TranslationProposal(job_id=job.id, chapter_id=chapter.id, kind=suggestion.kind,
                payload=json.dumps(suggestion.value, ensure_ascii=False),
                source_unit_ids=json.dumps(suggestion.source_unit_ids), status="suggested",
                provider=provider, model=model, prompt_version=job.prompt_version,
                source_max_chapter=chapter.ordinal))
        _finish_step(db, job)
        if over_budget or owner_over_budget:
            job.status = "failed"
            job.error_code = "user_budget_exhausted" if owner_over_budget else "budget_exhausted"
        db.commit()


def process_claim(factory: sessionmaker, job_id: str, token: str) -> None:
    with factory() as db:
        job = owns(db, job_id, token)
        if job is None:
            db.rollback()
            return
        if job.desired_state != "run":
            _finish_step(db, job)
            db.commit()
            return
        book = db.get(Book, job.book_id)
        from app.models import SourceVersion
        ambiguous_legacy = False
        if job.source_version is None and book.normalized_storage_key:
            matching_versions = db.scalars(select(SourceVersion.canonical_version).where(
                SourceVersion.book_id == book.id,
                SourceVersion.normalized_sha256 == job.source_hash)).all()
            ambiguous_legacy = len(matching_versions) > 1 or (
                len(matching_versions) == 1 and matching_versions[0] != book.canonical_version)
        if (ambiguous_legacy or
                job.source_version and job.source_version != book.canonical_version or
                book.normalized_sha256 and book.normalized_sha256 != job.source_hash):
            job.status = "needs_review"
            job.error_code = "source_changed"
            job.lease_token = None
            job.lease_expires_at = None
            db.commit()
            return
        chapters = db.scalars(select(Chapter).where(Chapter.book_id == job.book_id,
            Chapter.canonical_version == book.canonical_version,
            Chapter.translate_default.is_(True)).order_by(Chapter.ordinal)).all()
        db.commit()
    try:
        source = None if book.normalized_storage_key else load_job_source(book, job.source_hash)
        for chapter in chapters:
            if source is None:
                with factory() as db:
                    run = db.scalar(select(TranslationRun).where(
                        TranslationRun.chapter_id == chapter.id,
                        TranslationRun.target_language == job.target_language))
                    if run and run.status == "complete":
                        total = db.scalar(select(func.count(SourceUnit.id)).where(
                            SourceUnit.chapter_id == chapter.id,
                            SourceUnit.translate_default.is_(True))) or 0
                        done = db.scalar(select(func.count(func.distinct(TranslationRevision.unit_id)))
                            .join(SourceUnit).where(SourceUnit.chapter_id == chapter.id,
                                SourceUnit.translate_default.is_(True),
                                TranslationRevision.target_language == job.target_language,
                                TranslationRevision.status == "complete")) or 0
                        stale = db.scalar(select(func.count(TranslationStaleUnit.id))
                            .join(SourceUnit).where(SourceUnit.chapter_id == chapter.id,
                                TranslationStaleUnit.job_id == job_id,
                                TranslationStaleUnit.resolved_at.is_(None))) or 0
                        proposal = db.scalar(select(TranslationProposal).where(
                            TranslationProposal.job_id == job_id,
                            TranslationProposal.chapter_id == chapter.id,
                            TranslationProposal.kind == "summary",
                            TranslationProposal.status == "suggested")
                            .order_by(TranslationProposal.sequence.desc()))
                        if total and done == total and not stale and proposal and (
                            json.loads(proposal.payload).get("covered_count") == total):
                            db.rollback()
                            continue
                    db.rollback()
            chapter_source = chapter_text(book, chapter) if source is None else source
            with factory() as db:
                job = owns(db, job_id, token)
                if job is None:
                    db.rollback()
                    return
                units = db.scalars(select(SourceUnit).where(SourceUnit.chapter_id == chapter.id,
                                   SourceUnit.translate_default.is_(True))
                                   .order_by(SourceUnit.ordinal)).all()
                prior = db.scalar(select(TranslationProposal).where(
                    TranslationProposal.job_id == job.id, TranslationProposal.chapter_id == chapter.id,
                    TranslationProposal.kind == "summary", TranslationProposal.status == "suggested"
                    ).order_by(TranslationProposal.sequence.desc()))
                covered = json.loads(prior.payload).get("covered_count", 0) if prior else 0
                planned = []
                completed = 0
                for unit in units:
                    stale = _stale(db, job.id, unit.id)
                    item = _plan_unit(db, job, chapter, unit, chapter_source, bool(stale),
                                      chapter.source_start if source is None else 0)
                    latest = _latest(db, unit.id, job.target_language)
                    valid = latest and not stale and (latest.provider == "human" or
                            latest.input_fingerprint is None or latest.input_fingerprint == item[4] or
                            latest.job_id == job.id and latest.source_hash == unit.source_hash)
                    if valid:
                        if planned:
                            break
                        completed += 1
                    else:
                        planned.append((unit, *item))
                if covered < completed:
                    db.commit()
                    process_recap(factory, job_id, token, chapter, units, completed, prior)
                    return
                if planned:
                    batch = planned[:job.max_batch_units]
                    _run_for_chapter(db, job, chapter)
                    db.commit()
                    process_translation(factory, job_id, token, chapter.id, batch)
                    return
                if covered != len(units):
                    raise JobConfigurationError()
                run = _run_for_chapter(db, job, chapter)
                run.status = "complete"
                db.commit()
        with factory() as db:
            job = owns(db, job_id, token)
            if job is None:
                db.rollback()
                return
            total = db.scalar(select(func.count(SourceUnit.id)).join(Chapter).where(
                Chapter.book_id == job.book_id, Chapter.canonical_version == book.canonical_version,
                SourceUnit.translate_default.is_(True))) or 0
            stale = db.scalar(select(func.count(TranslationStaleUnit.id)).where(
                TranslationStaleUnit.job_id == job.id, TranslationStaleUnit.resolved_at.is_(None))) or 0
            if total != job.total_units or stale or job.desired_state != "run":
                _finish_step(db, job)
            else:
                job.status = "completed"
                job.completed_units = total
                job.stale_units = 0
                job.lease_token = None
                job.lease_expires_at = None
            db.commit()
    except Exception as exc:
        code, _ = _classify(exc)
        with factory() as db:
            job = owns(db, job_id, token)
            if job:
                # Provider calls have their own persisted attempts and bounded
                # retries. Errors here occur before a reservation or outside a
                # provider call; scheduling them again without an attempt would
                # create an unlimited retry loop.
                job.status = "failed"
                job.error_code = code
                job.next_attempt_at = None
                job.lease_token = None
                job.lease_expires_at = None
                db.commit()
            else:
                db.rollback()


def run_once(factory: sessionmaker, owner: str, job_id: str | None = None) -> str | None:
    claimed = claim(factory, owner, job_id)
    if claimed is None:
        return None
    process_claim(factory, *claimed)
    return claimed[0]
