import json
import os

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models import (Chapter, SourceUnit, ChapterSummary, ChapterSummaryRevision, CharacterFact,
                        CharacterFactRevision, GlossaryEntry, GlossaryRevision, TranslationJob,
                        TranslationProposal, TranslationRevision, TranslationStaleUnit)
from app.services.chapter_translation import require_book
from app.services.translation_jobs import control_job, create_job, job_progress, mark_stale

def private_development_only() -> None:
    if os.getenv("PHASE_C_PRIVATE_ENABLED") != "1":
        raise HTTPException(503, "Translation jobs are disabled in this deployment")


router = APIRouter(tags=["Translation Jobs"], dependencies=[Depends(private_development_only)])


class JobCreate(BaseModel):
    target_language: str = Field(min_length=2, max_length=80)
    max_requests: int = Field(default=100, ge=1, le=10000)
    max_tokens: int = Field(default=200000, ge=1, le=100000000)
    max_cost_microusd: int = Field(default=0, ge=0)
    max_batch_units: int = Field(default=4, ge=1, le=8)
    max_attempts: int = Field(default=3, ge=1, le=10)
    style_instructions: str = Field(default="", max_length=500)


class JobOut(BaseModel):
    id: str
    book_id: str
    target_language: str
    status: str
    desired_state: str
    provider: str
    model: str
    completed_units: int
    total_units: int
    stale_units: int
    requests_used: int
    max_requests: int
    tokens_used: int
    max_tokens: int
    cost_used_microusd: int
    max_cost_microusd: int
    error_code: str | None
    lease_expires_at: str | None
    error_detail: str | None = None
    retry_eligible: bool = False
    next_attempt_at: str | None = None
    reported_tokens: int = 0
    unknown_reserved_tokens: int = 0
    remaining_requests: int = 0
    remaining_tokens: int = 0
    fallback_proposal: dict | None = None
    provider_history: list[dict] = Field(default_factory=list)


class ProposalOut(BaseModel):
    id: str
    kind: str
    payload: dict
    source_unit_ids: list[str]
    status: str
    provider: str
    model: str
    source_max_chapter: int


class ReviewRequest(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    provenance: str = Field(min_length=1, max_length=120)


class ResultUnit(BaseModel):
    chapter_id: str
    chapter_ordinal: int
    unit_id: str
    unit_ordinal: int
    source_start: int
    source_end: int
    revision: int | None
    translated_text: str | None
    provider: str | None
    stale: bool


class JobResult(BaseModel):
    job_id: str
    status: str
    total_units: int
    offset: int
    limit: int
    units: list[ResultUnit]


def _job(db: Session, job_id: str) -> TranslationJob:
    job = db.get(TranslationJob, job_id)
    if job is None:
        raise HTTPException(404, "Translation job not found")
    require_book(db, job.book_id)
    return job


def _out(db: Session, job: TranslationJob) -> dict:
    value = job_progress(db, job)
    value["lease_expires_at"] = value["lease_expires_at"].isoformat() if value["lease_expires_at"] else None
    value["next_attempt_at"] = value["next_attempt_at"].isoformat() if value["next_attempt_at"] else None
    if value["fallback_proposal"]:
        value["fallback_proposal"]["expires_at"] = value["fallback_proposal"]["expires_at"].isoformat()
    return value


@router.post("/translation/books/{book_id}/jobs", status_code=202, response_model=JobOut)
def start_job(book_id: str, body: JobCreate, idempotency_key: str | None = Header(default=None, max_length=120),
              db: Session = Depends(get_db)):
    from app.services.chapter_translation import provider_config
    require_book(db, book_id)
    provider, _ = provider_config(for_job=True)
    try:
        rate = int(os.getenv("GEMINI_COST_RATE_MICROUSD_PER_MILLION", "0")) if provider == "gemini" else 0
    except ValueError as exc:
        raise HTTPException(503, "Translation pricing configuration is invalid") from exc
    job = create_job(db, book_id, body.target_language, idempotency_key,
        body.max_requests, body.max_tokens, body.max_cost_microusd,
        rate, body.max_batch_units, body.max_attempts, body.style_instructions)
    return _out(db, job)


class FallbackDecision(BaseModel):
    decision: str = Field(pattern="^(approve|decline)$")


@router.post("/translation/jobs/{job_id}/fallback/{proposal_id}", response_model=JobOut)
def decide_fallback(job_id: str, proposal_id: str, body: FallbackDecision,
                    db: Session = Depends(get_db)):
    from app.services.translation_handoff import decide, ollama_ready
    from app.models.translation import TranslationFallbackProposal
    _job(db, job_id)  # Owner check before reading proposal state.
    proposal = db.get(TranslationFallbackProposal, proposal_id)
    if proposal is None or proposal.job_id != job_id:
        raise HTTPException(404, "Fallback proposal not found")
    model = proposal.to_model
    db.rollback()  # Do not hold a DB transaction through local model preflight.
    ready = ollama_ready(model) if body.decision == "approve" else False
    return _out(db, decide(db, job_id, proposal_id, body.decision, ready))


@router.get("/translation/books/{book_id}/jobs", response_model=list[JobOut])
def list_jobs(book_id: str, limit: int = Query(default=20, ge=1, le=100),
              offset: int = Query(default=0, ge=0), db: Session = Depends(get_db)):
    require_book(db, book_id)
    jobs = db.scalars(select(TranslationJob).where(TranslationJob.book_id == book_id)
        .order_by(TranslationJob.created_at.desc(), TranslationJob.id.desc()).offset(offset).limit(limit)).all()
    return [_out(db, job) for job in jobs]


@router.get("/translation/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str, db: Session = Depends(get_db)):
    return _out(db, _job(db, job_id))


@router.get("/translation/jobs/{job_id}/translations", response_model=JobResult)
def job_translations(job_id: str, offset: int = Query(default=0, ge=0),
                     limit: int = Query(default=50, ge=1, le=100), db: Session = Depends(get_db)):
    job = _job(db, job_id)
    from app.models import Book, SourceVersion
    book = db.get(Book, job.book_id)
    version = db.scalar(select(SourceVersion.canonical_version).where(
        SourceVersion.book_id == job.book_id, SourceVersion.normalized_sha256 == job.source_hash))
    version = version or book.canonical_version
    pairs = db.execute(select(SourceUnit, Chapter).join(Chapter).where(
        Chapter.book_id == job.book_id, Chapter.canonical_version == version,
        SourceUnit.translate_default.is_(True))
        .order_by(Chapter.ordinal, SourceUnit.ordinal).offset(offset).limit(limit)).all()
    items = []
    for unit, chapter in pairs:
        revision = db.scalar(select(TranslationRevision).where(
            TranslationRevision.unit_id == unit.id,
            TranslationRevision.target_language == job.target_language,
            TranslationRevision.status == "complete").order_by(TranslationRevision.revision.desc()))
        stale = db.scalar(select(TranslationStaleUnit.id).where(
            TranslationStaleUnit.job_id == job_id, TranslationStaleUnit.unit_id == unit.id,
            TranslationStaleUnit.resolved_at.is_(None))) is not None
        items.append({"chapter_id": chapter.id, "chapter_ordinal": chapter.ordinal,
            "unit_id": unit.id, "unit_ordinal": unit.ordinal,
            "source_start": unit.source_start, "source_end": unit.source_end,
            "revision": revision.revision if revision else None,
            "translated_text": revision.translated_text if revision else None,
            "provider": revision.provider if revision else None, "stale": stale})
    return {"job_id": job.id, "status": job.status, "total_units": job.total_units,
            "offset": offset, "limit": limit, "units": items}


@router.post("/translation/jobs/{job_id}/pause", response_model=JobOut)
def pause(job_id: str, db: Session = Depends(get_db)):
    return _out(db, control_job(db, _job(db, job_id), "pause"))


@router.post("/translation/jobs/{job_id}/resume", response_model=JobOut)
def resume(job_id: str, db: Session = Depends(get_db)):
    return _out(db, control_job(db, _job(db, job_id), "resume"))


@router.post("/translation/jobs/{job_id}/retry", response_model=JobOut)
def retry(job_id: str, db: Session = Depends(get_db)):
    return _out(db, control_job(db, _job(db, job_id), "retry"))


@router.post("/translation/jobs/{job_id}/cancel", response_model=JobOut)
def cancel(job_id: str, db: Session = Depends(get_db)):
    return _out(db, control_job(db, _job(db, job_id), "cancel"))


@router.get("/translation/jobs/{job_id}/proposals", response_model=list[ProposalOut])
def proposals(job_id: str, limit: int = Query(default=50, ge=1, le=100),
              offset: int = Query(default=0, ge=0), db: Session = Depends(get_db)):
    _job(db, job_id)
    rows = db.scalars(select(TranslationProposal).where(TranslationProposal.job_id == job_id)
        .order_by(TranslationProposal.created_at, TranslationProposal.id).offset(offset).limit(limit)).all()
    return [{"id": p.id, "kind": p.kind, "payload": json.loads(p.payload),
             "source_unit_ids": json.loads(p.source_unit_ids), "status": p.status,
             "provider": p.provider, "model": p.model, "source_max_chapter": p.source_max_chapter} for p in rows]


@router.post("/translation/jobs/{job_id}/proposals/{proposal_id}/review", response_model=ProposalOut)
def review(job_id: str, proposal_id: str, body: ReviewRequest, db: Session = Depends(get_db)):
    job = _job(db, job_id)
    p = db.get(TranslationProposal, proposal_id)
    if p is None or p.job_id != job_id:
        raise HTTPException(404, "Proposal not found")
    if p.status != "suggested":
        raise HTTPException(409, "Proposal was already reviewed or superseded")
    data = json.loads(p.payload)
    provenance = f"proposal:{p.id}:{body.provenance}"[:255]
    if body.decision == "approve":
        if p.kind == "summary":
            if not isinstance(data.get("summary"), str) or not data["summary"].strip():
                raise HTTPException(422, "Summary proposal is incomplete")
            item = db.scalar(select(ChapterSummary).where(ChapterSummary.chapter_id == p.chapter_id,
                ChapterSummary.target_language == job.target_language))
            if item is None:
                item = ChapterSummary(chapter_id=p.chapter_id, target_language=job.target_language,
                    summary=data["summary"], approval="approved", provenance=provenance)
                db.add(item)
                db.flush()
            else:
                item.version += 1
                item.summary = data["summary"]
                item.approval = "approved"
                item.provenance = provenance
            db.add(ChapterSummaryRevision(summary_id=item.id, version=item.version,
                summary=item.summary, provenance=provenance, approval="approved"))
            mark_stale(db, job.book_id, job.target_language, p.source_max_chapter + 1, "summary_approved", False)
        elif p.kind == "glossary":
            term, translation = data.get("source_term"), data.get("translation")
            if not term or not translation or len(term) > 255 or len(translation) > 255:
                raise HTTPException(422, "Glossary proposal is incomplete")
            item = db.scalar(select(GlossaryEntry).where(GlossaryEntry.book_id == job.book_id,
                GlossaryEntry.target_language == job.target_language, GlossaryEntry.source_term == term))
            if item is None:
                item = GlossaryEntry(book_id=job.book_id, source_term=term,
                    target_language=job.target_language, translation=translation, locked=False,
                    approval="approved", provenance=provenance,
                    known_from_chapter=p.source_max_chapter)
                db.add(item)
                db.flush()
            else:
                item.version += 1
                item.translation = translation
                item.approval = "approved"
                item.provenance = provenance
                item.known_from_chapter = p.source_max_chapter
            db.add(GlossaryRevision(entry_id=item.id, version=item.version,
                translation=item.translation, locked=item.locked, approval=item.approval,
                provenance=provenance, known_from_chapter=item.known_from_chapter))
            mark_stale(db, job.book_id, job.target_language, p.source_max_chapter, "glossary_approved", False)
        elif p.kind == "character":
            name, kind, key, value = (data.get(k) for k in
                ("character_name", "fact_kind", "fact_key", "fact_value"))
            if not all((name, kind, key, value)) or kind not in {"alias", "relationship", "attribute", "pronoun", "address"}:
                raise HTTPException(422, "Character proposal is incomplete")
            if len(name) > 255 or len(key) > 255 or len(value) > 500:
                raise HTTPException(422, "Character proposal exceeds field limits")
            item = db.scalar(select(CharacterFact).where(CharacterFact.book_id == job.book_id,
                CharacterFact.character_name == name, CharacterFact.fact_kind == kind,
                CharacterFact.fact_key == key, CharacterFact.valid_from == p.source_max_chapter))
            if item is None:
                item = CharacterFact(book_id=job.book_id, character_name=name, fact_kind=kind,
                    fact_key=key, fact_value=value, valid_from=p.source_max_chapter,
                    known_from_chapter=p.source_max_chapter, approval="approved", provenance=provenance)
                db.add(item)
                db.flush()
            else:
                item.version += 1
                item.fact_value = value
                item.approval = "approved"
                item.known_from_chapter = p.source_max_chapter
                item.provenance = provenance
            db.add(CharacterFactRevision(fact_id=item.id, version=item.version, fact_value=value,
                valid_until=None, approval="approved", provenance=provenance,
                known_from_chapter=item.known_from_chapter))
            mark_stale(db, job.book_id, None, p.source_max_chapter, "character_approved", False)
        else:
            raise HTTPException(422, "Unknown proposal kind")
        p.status = "approved"
    else:
        p.status = "rejected"
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Proposal conflicts with existing memory") from exc
    return {"id": p.id, "kind": p.kind, "payload": data,
            "source_unit_ids": json.loads(p.source_unit_ids), "status": p.status,
            "provider": p.provider, "model": p.model, "source_max_chapter": p.source_max_chapter}
