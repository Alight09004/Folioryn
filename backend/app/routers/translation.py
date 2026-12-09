from typing import Literal
from datetime import datetime
import json
import os

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models import (Chapter, SourceUnit, ChapterSummary, ChapterSummaryRevision, TranslationRun, TranslationRevision,
                        GlossaryEntry, GlossaryRevision, CharacterFact, CharacterFactRevision)
from app.services.chapter_translation import materialize, require_book, translate_chapter, segment, source_text
from app.services.source_access import unit_text
from app.services.translation_jobs import mark_stale

router = APIRouter(prefix="/translation/books/{book_id}", tags=["Translation"])
Approval = Literal["approved", "suggested"]
FactKind = Literal["alias", "relationship", "attribute", "pronoun", "address"]


class GlossaryWrite(BaseModel):
    source_term: str = Field(min_length=1, max_length=255)
    target_language: str = Field(min_length=2, max_length=80)
    translation: str = Field(min_length=1, max_length=255)
    locked: bool = False
    approval: Approval = "suggested"
    provenance: str = Field(min_length=1, max_length=255)
    known_from_chapter: int | None = Field(default=None, ge=1)


class GlossaryCorrection(BaseModel):
    translation: str = Field(min_length=1, max_length=255)
    locked: bool
    approval: Approval
    provenance: str = Field(min_length=1, max_length=255)
    known_from_chapter: int | None = Field(default=None, ge=1)


class CharacterWrite(BaseModel):
    character_name: str = Field(min_length=1, max_length=255)
    fact_kind: FactKind
    fact_key: str = Field(min_length=1, max_length=255)
    fact_value: str = Field(min_length=1, max_length=500)
    valid_from: int = Field(default=1, ge=1)
    valid_until: int | None = Field(default=None, ge=1)
    approval: Approval = "suggested"
    provenance: str = Field(min_length=1, max_length=255)
    known_from_chapter: int | None = Field(default=None, ge=1)


class CharacterCorrection(BaseModel):
    fact_value: str = Field(min_length=1, max_length=500)
    valid_until: int | None = Field(default=None, ge=1)
    approval: Approval
    provenance: str = Field(min_length=1, max_length=255)
    known_from_chapter: int | None = Field(default=None, ge=1)


class TranslateRequest(BaseModel):
    target_language: str = Field(min_length=2, max_length=80)
    max_units: int = Field(default=5, ge=1, le=20)


class TranslationCorrection(BaseModel):
    target_language: str = Field(min_length=2, max_length=80)
    translated_text: str = Field(min_length=1)


class SummaryWrite(BaseModel):
    target_language: str = Field(min_length=2, max_length=80)
    summary: str = Field(min_length=1, max_length=1000)
    approval: Approval = "suggested"
    provenance: str = Field(min_length=1, max_length=255)


class ChapterProgress(BaseModel):
    target_language: str
    status: str


class ChapterOut(BaseModel):
    id: str
    ordinal: int
    title: str
    source_start: int
    source_end: int
    unit_count: int
    document_role: str = "main"
    structure_confidence: str = "unverified"
    hierarchy_level: int = 0
    translations: list[ChapterProgress]


class SummaryOut(SummaryWrite):
    id: str
    chapter_id: str | None = None
    version: int


class GlossaryOut(GlossaryWrite):
    id: str
    version: int


class GlossaryHistory(BaseModel):
    version: int
    translation: str
    locked: bool
    approval: Approval
    provenance: str


class CharacterOut(CharacterWrite):
    id: str
    version: int


class CharacterHistory(BaseModel):
    version: int
    fact_value: str
    valid_until: int | None
    approval: Approval
    provenance: str


class TranslationProgress(BaseModel):
    run_id: str
    chapter_id: str
    status: str
    completed_units: int
    total_units: int
    provider: str
    model: str


class TranslationOut(BaseModel):
    unit_id: str
    unit_ordinal: int
    source_start: int
    source_end: int
    source_hash: str
    revision: int
    translated_text: str
    memory_snapshot: str
    provider: str
    model: str
    status: str
    created_at: datetime


class ReaderUnit(BaseModel):
    unit_id: str
    ordinal: int
    source_start: int
    source_end: int
    original: str
    translated: str | None
    revision: int | None
    provider: str | None


class ReaderPage(BaseModel):
    book_id: str
    chapter_id: str
    chapter_title: str
    target_language: str
    offset: int
    limit: int
    total_units: int
    units: list[ReaderUnit]


class CorrectionOut(BaseModel):
    id: str
    unit_id: str
    revision: int
    translated_text: str
    provider: str


def _commit(db):
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Conflicting translation record") from exc


def _glossary(item):
    return {k: getattr(item, k) for k in ("id", "source_term", "target_language", "translation",
            "locked", "approval", "provenance", "version", "known_from_chapter")}


def _fact(item):
    return {k: getattr(item, k) for k in ("id", "character_name", "fact_kind", "fact_key", "fact_value",
            "valid_from", "valid_until", "approval", "provenance", "version", "known_from_chapter")}


def _active_chapter(db: Session, book, chapter_id: str) -> Chapter:
    chapter = db.get(Chapter, chapter_id)
    if not chapter or chapter.book_id != book.id or chapter.canonical_version != book.canonical_version:
        raise HTTPException(404, "Chapter not found in active source")
    return chapter


@router.get("/chapters", response_model=list[ChapterOut])
def chapters(book_id: str, db: Session = Depends(get_db)):
    def level(chapter: Chapter) -> int:
        try:
            value = json.loads(chapter.source_locator or "{}").get("hierarchy_level", 0)
            return value if isinstance(value, int) and 0 <= value <= 12 else 0
        except (TypeError, ValueError, AttributeError):
            return 0

    book = require_book(db, book_id)
    chapters = db.scalars(select(Chapter).where(Chapter.book_id == book_id,
        Chapter.canonical_version == book.canonical_version).order_by(Chapter.ordinal)).all()
    if not chapters:
        db.rollback()
        return [{"id": chapter.id, "ordinal": chapter.ordinal, "title": chapter.title,
                 "source_start": chapter.source_start, "source_end": chapter.source_end,
                 "unit_count": len(units), "translations": []}
                for chapter, units in segment(source_text(book), book_id)]
    result = []
    for chapter in chapters:
        total = db.scalar(select(func.count(SourceUnit.id)).where(SourceUnit.chapter_id == chapter.id))
        runs = db.scalars(select(TranslationRun).where(TranslationRun.chapter_id == chapter.id)).all()
        result.append({"id": chapter.id, "ordinal": chapter.ordinal, "title": chapter.title,
                       "source_start": chapter.source_start, "source_end": chapter.source_end,
                       "unit_count": total, "document_role": chapter.document_role,
                       "structure_confidence": chapter.structure_confidence,
                       "hierarchy_level": level(chapter),
                       "translations": [{"target_language": r.target_language, "status": r.status}
                                        for r in runs]})
    return result


@router.post("/chapters/materialize", response_model=list[ChapterOut])
def materialize_chapters(book_id: str, db: Session = Depends(get_db)):
    materialize(db, book_id)
    return chapters(book_id, db)


@router.put("/chapters/{chapter_id}/summary", response_model=SummaryOut)
def upsert_summary(book_id: str, chapter_id: str, body: SummaryWrite, db: Session = Depends(get_db)):
    materialize(db, book_id)
    chapter = _active_chapter(db, require_book(db, book_id), chapter_id)
    item = db.scalar(select(ChapterSummary).where(ChapterSummary.chapter_id == chapter_id,
                    ChapterSummary.target_language == body.target_language))
    if item is None:
        item = ChapterSummary(chapter_id=chapter_id, **body.model_dump())
        db.add(item)
    else:
        item.version += 1
        for key, value in body.model_dump().items():
            setattr(item, key, value)
    db.flush()
    db.add(ChapterSummaryRevision(summary_id=item.id, version=item.version, summary=item.summary,
                                  approval=item.approval, provenance=item.provenance))
    mark_stale(db, book_id, body.target_language, chapter.ordinal + 1, "summary_changed", False)
    _commit(db)
    return {"id": item.id, "chapter_id": chapter_id, "target_language": item.target_language,
            "summary": item.summary, "approval": item.approval, "provenance": item.provenance,
            "version": item.version}


@router.get("/chapters/{chapter_id}/summary", response_model=list[SummaryOut])
def chapter_summaries(book_id: str, chapter_id: str, db: Session = Depends(get_db)):
    chapter = _active_chapter(db, require_book(db, book_id), chapter_id)
    return [{"id": x.id, "target_language": x.target_language, "summary": x.summary,
             "approval": x.approval, "provenance": x.provenance, "version": x.version} for x in db.scalars(
                 select(ChapterSummary).where(ChapterSummary.chapter_id == chapter_id)).all()]


@router.post("/glossary", status_code=201, response_model=GlossaryOut)
def create_glossary(book_id: str, body: GlossaryWrite, db: Session = Depends(get_db)):
    require_book(db, book_id)
    item = GlossaryEntry(book_id=book_id, **body.model_dump())
    db.add(item)
    db.flush()
    db.add(GlossaryRevision(entry_id=item.id, version=1, translation=item.translation,
                            locked=item.locked, approval=item.approval, provenance=item.provenance,
                            known_from_chapter=item.known_from_chapter))
    if item.approval == "approved":
        mark_stale(db, book_id, item.target_language, item.known_from_chapter or 1, "glossary_changed", False)
    _commit(db)
    return _glossary(item)


@router.get("/glossary", response_model=list[GlossaryOut])
def list_glossary(book_id: str, db: Session = Depends(get_db)):
    require_book(db, book_id)
    return [_glossary(x) for x in db.scalars(select(GlossaryEntry).where(GlossaryEntry.book_id == book_id)).all()]


@router.put("/glossary/{entry_id}", response_model=GlossaryOut)
def correct_glossary(book_id: str, entry_id: str, body: GlossaryCorrection, db: Session = Depends(get_db)):
    require_book(db, book_id)
    item = db.get(GlossaryEntry, entry_id)
    if item is None or item.book_id != book_id:
        raise HTTPException(404, "Glossary entry not found")
    item.version += 1
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(item, key, value)
    db.add(GlossaryRevision(entry_id=item.id, version=item.version, translation=item.translation,
                            locked=item.locked, approval=item.approval, provenance=item.provenance,
                            known_from_chapter=item.known_from_chapter))
    mark_stale(db, book_id, item.target_language, item.known_from_chapter or 1, "glossary_changed", False)
    _commit(db)
    return _glossary(item)


@router.get("/glossary/{entry_id}/revisions", response_model=list[GlossaryHistory])
def glossary_revisions(book_id: str, entry_id: str, db: Session = Depends(get_db)):
    require_book(db, book_id)
    item = db.get(GlossaryEntry, entry_id)
    if item is None or item.book_id != book_id:
        raise HTTPException(404, "Glossary entry not found")
    return [{"version": r.version, "translation": r.translation, "locked": r.locked,
             "approval": r.approval, "provenance": r.provenance} for r in db.scalars(
                 select(GlossaryRevision).where(GlossaryRevision.entry_id == entry_id).order_by(GlossaryRevision.version)).all()]


@router.post("/characters", status_code=201, response_model=CharacterOut)
def create_character(book_id: str, body: CharacterWrite, db: Session = Depends(get_db)):
    require_book(db, book_id)
    if body.valid_until is not None and body.valid_until < body.valid_from:
        raise HTTPException(422, "valid_until precedes valid_from")
    item = CharacterFact(book_id=book_id, **body.model_dump())
    db.add(item)
    db.flush()
    db.add(CharacterFactRevision(fact_id=item.id, version=1, fact_value=item.fact_value,
                                 valid_until=item.valid_until, approval=item.approval, provenance=item.provenance,
                                 known_from_chapter=item.known_from_chapter))
    if item.approval == "approved":
        mark_stale(db, book_id, None, item.known_from_chapter or item.valid_from, "character_changed", False)
    _commit(db)
    return _fact(item)


@router.get("/characters", response_model=list[CharacterOut])
def list_characters(book_id: str, db: Session = Depends(get_db)):
    require_book(db, book_id)
    return [_fact(x) for x in db.scalars(select(CharacterFact).where(CharacterFact.book_id == book_id)).all()]


@router.put("/characters/{fact_id}", response_model=CharacterOut)
def correct_character(book_id: str, fact_id: str, body: CharacterCorrection, db: Session = Depends(get_db)):
    require_book(db, book_id)
    item = db.get(CharacterFact, fact_id)
    if item is None or item.book_id != book_id:
        raise HTTPException(404, "Character fact not found")
    if body.valid_until is not None and body.valid_until < item.valid_from:
        raise HTTPException(422, "valid_until precedes valid_from")
    item.version += 1
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(item, key, value)
    db.add(CharacterFactRevision(fact_id=item.id, version=item.version, fact_value=item.fact_value,
                                 valid_until=item.valid_until, approval=item.approval, provenance=item.provenance,
                                 known_from_chapter=item.known_from_chapter))
    mark_stale(db, book_id, None, item.known_from_chapter or item.valid_from, "character_changed", False)
    _commit(db)
    return _fact(item)


@router.get("/characters/{fact_id}/revisions", response_model=list[CharacterHistory])
def character_revisions(book_id: str, fact_id: str, db: Session = Depends(get_db)):
    require_book(db, book_id)
    item = db.get(CharacterFact, fact_id)
    if item is None or item.book_id != book_id:
        raise HTTPException(404, "Character fact not found")
    return [{"version": r.version, "fact_value": r.fact_value, "valid_until": r.valid_until,
             "approval": r.approval, "provenance": r.provenance} for r in db.scalars(
                 select(CharacterFactRevision).where(CharacterFactRevision.fact_id == fact_id).order_by(CharacterFactRevision.version)).all()]


@router.post("/memory/extract")
def extract_memory(
    book_id: str,
    target_language: str = Query(default="Vietnamese", min_length=2),
    db: Session = Depends(get_db),
):
    from app.services.chapter_translation import provider_config
    from app.services.translation import extract_book_memory

    book = require_book(db, book_id)
    rows = db.execute(
        select(SourceUnit, Chapter)
        .join(Chapter)
        .where(
            Chapter.book_id == book_id,
            Chapter.canonical_version == book.canonical_version,
            SourceUnit.document_role.notin_(("page_label", "contents")),
        )
        .order_by(Chapter.ordinal, SourceUnit.ordinal)
        .limit(12)
    ).all()
    if not rows:
        return {"glossary_added": 0, "characters_added": 0}

    passages = [(u.id, unit_text(book, ch, u)) for u, ch in rows]
    unit_chapter = {u.id: ch.ordinal for u, ch in rows}
    provider, model = provider_config(for_job=True)
    suggestions = extract_book_memory(passages, target_language, provider, model)

    existing_terms = {
        g.source_term.casefold()
        for g in db.scalars(
            select(GlossaryEntry).where(
                GlossaryEntry.book_id == book_id,
                GlossaryEntry.target_language == target_language,
            )
        ).all()
    }
    existing_facts = {
        (f.character_name.casefold(), f.fact_kind, f.fact_key.casefold())
        for f in db.scalars(select(CharacterFact).where(CharacterFact.book_id == book_id)).all()
    }

    g_added = 0
    c_added = 0
    for s in suggestions:
        first_ch = min((unit_chapter.get(uid, 1) for uid in s.source_unit_ids), default=1)
        if s.kind == "glossary":
            term = (s.value.get("source_term") or "").strip()[:255]
            trans = (s.value.get("translation") or "").strip()[:255]
            if not term or not trans or term.casefold() in existing_terms:
                continue
            existing_terms.add(term.casefold())
            item = GlossaryEntry(
                book_id=book_id,
                source_term=term,
                target_language=target_language,
                translation=trans,
                locked=False,
                approval="suggested",
                provenance="ai",
                known_from_chapter=first_ch,
            )
            db.add(item)
            db.flush()
            db.add(
                GlossaryRevision(
                    entry_id=item.id,
                    version=1,
                    translation=item.translation,
                    locked=False,
                    approval="suggested",
                    provenance="ai",
                    known_from_chapter=first_ch,
                )
            )
            g_added += 1
        elif s.kind == "character":
            cname = (s.value.get("character_name") or "").strip()[:255]
            fkind = (s.value.get("fact_kind") or "attribute").strip()
            if fkind not in {"alias", "relationship", "attribute", "pronoun", "address"}:
                fkind = "attribute"
            fkey = (s.value.get("fact_key") or fkind).strip()[:255]
            fval = (s.value.get("fact_value") or "").strip()[:500]
            sig = (cname.casefold(), fkind, fkey.casefold())
            if not cname or not fval or sig in existing_facts:
                continue
            existing_facts.add(sig)
            fact = CharacterFact(
                book_id=book_id,
                character_name=cname,
                fact_kind=fkind,
                fact_key=fkey,
                fact_value=fval,
                valid_from=1,
                valid_until=None,
                approval="suggested",
                provenance="ai",
                known_from_chapter=first_ch,
            )
            db.add(fact)
            db.flush()
            db.add(
                CharacterFactRevision(
                    fact_id=fact.id,
                    version=1,
                    fact_value=fact.fact_value,
                    valid_until=None,
                    approval="suggested",
                    provenance="ai",
                    known_from_chapter=first_ch,
                )
            )
            c_added += 1

    _commit(db)
    return {"glossary_added": g_added, "characters_added": c_added}


@router.post("/chapters/{chapter_id}/translate", response_model=TranslationProgress)
def translate(book_id: str, chapter_id: str, body: TranslateRequest, db: Session = Depends(get_db)):
    if os.getenv("PHASE_C_PRIVATE_ENABLED") == "1":
        raise HTTPException(409, "Use a book translation job while the Phase C worker is enabled")
    materialize(db, book_id)
    return translate_chapter(db, book_id, chapter_id, body.target_language, body.max_units)


@router.get("/chapters/{chapter_id}/translations", response_model=list[TranslationOut])
def translations(book_id: str, chapter_id: str, target_language: str = Query(min_length=2), db: Session = Depends(get_db)):
    chapter = _active_chapter(db, require_book(db, book_id), chapter_id)
    rows = db.execute(select(TranslationRevision, SourceUnit).join(SourceUnit).where(
        SourceUnit.chapter_id == chapter_id, TranslationRevision.target_language == target_language
    ).order_by(SourceUnit.ordinal, TranslationRevision.revision)).all()
    return [{"unit_id": u.id, "unit_ordinal": u.ordinal, "source_start": u.source_start,
             "source_end": u.source_end, "source_hash": r.source_hash,
             "revision": r.revision, "translated_text": r.translated_text,
             "memory_snapshot": r.memory_snapshot, "provider": r.provider,
             "model": r.model, "status": r.status, "created_at": r.created_at} for r, u in rows]


@router.get("/chapters/{chapter_id}/reader", response_model=ReaderPage)
def chapter_reader(book_id: str, chapter_id: str, target_language: str = Query(default="Vietnamese", min_length=2),
                   offset: int = Query(default=0, ge=0), limit: int = Query(default=20, ge=1, le=50),
                   db: Session = Depends(get_db)):
    book = require_book(db, book_id)
    chapter = _active_chapter(db, book, chapter_id)
    total = db.scalar(select(func.count(SourceUnit.id)).where(SourceUnit.chapter_id == chapter_id)) or 0
    units = db.scalars(select(SourceUnit).where(SourceUnit.chapter_id == chapter_id)
        .order_by(SourceUnit.ordinal).offset(offset).limit(limit)).all()
    result = []
    for unit in units:
        revision = db.scalar(select(TranslationRevision).where(
            TranslationRevision.unit_id == unit.id,
            TranslationRevision.target_language == target_language,
            TranslationRevision.status == "complete").order_by(TranslationRevision.revision.desc()))
        result.append({"unit_id": unit.id, "ordinal": unit.ordinal,
            "source_start": unit.source_start, "source_end": unit.source_end,
            "original": unit_text(book, chapter, unit),
            "translated": revision.translated_text if revision else None,
            "revision": revision.revision if revision else None,
            "provider": revision.provider if revision else None})
    return {"book_id": book_id, "chapter_id": chapter_id, "chapter_title": chapter.title,
        "target_language": target_language, "offset": offset, "limit": limit,
        "total_units": total, "units": result}


@router.post("/chapters/{chapter_id}/units/{unit_id}/corrections", status_code=201, response_model=CorrectionOut)
def correct_translation(book_id: str, chapter_id: str, unit_id: str, body: TranslationCorrection,
                        db: Session = Depends(get_db)):
    chapter = _active_chapter(db, require_book(db, book_id), chapter_id)
    unit = db.get(SourceUnit, unit_id)
    if chapter is None or chapter.book_id != book_id or unit is None or unit.chapter_id != chapter_id:
        raise HTTPException(404, "Translation unit not found")
    run = db.scalar(select(TranslationRun).where(TranslationRun.chapter_id == chapter_id,
                    TranslationRun.target_language == body.target_language))
    previous = db.scalar(select(TranslationRevision).where(TranslationRevision.unit_id == unit_id,
                    TranslationRevision.target_language == body.target_language
                    ).order_by(TranslationRevision.revision.desc()))
    if run is None or previous is None:
        raise HTTPException(409, "Translate this unit before correcting it")
    revision = TranslationRevision(unit_id=unit_id, run_id=run.id, target_language=body.target_language,
                                   revision=previous.revision + 1, translated_text=body.translated_text.strip(),
                                   source_hash=unit.source_hash, memory_snapshot=previous.memory_snapshot,
                                   provider="human", model="manual", status="complete")
    if not revision.translated_text:
        raise HTTPException(422, "Translation cannot be blank")
    db.add(revision)
    mark_stale(db, book_id, body.target_language, chapter.ordinal, "human_translation_corrected", False)
    _commit(db)
    return {"id": revision.id, "unit_id": unit_id, "revision": revision.revision,
            "translated_text": revision.translated_text, "provider": "human"}


class HighlightIn(BaseModel):
    color: str = Field(default="blue", max_length=24)
    note: str | None = Field(default=None, max_length=2000)


class HighlightOut(BaseModel):
    id: str
    book_id: str
    chapter_id: str
    unit_id: str
    color: str
    note: str | None
    created_at: datetime


@router.get("/highlights", response_model=list[HighlightOut])
def list_highlights(
    book_id: str,
    chapter_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    from app.core.auth import owner_id
    from app.models.identity import ReaderHighlight

    require_book(db, book_id)
    owner = owner_id(db)
    query = select(ReaderHighlight).where(
        ReaderHighlight.book_id == book_id,
        ReaderHighlight.owner_id == owner,
    )
    if chapter_id:
        query = query.where(ReaderHighlight.chapter_id == chapter_id)
    rows = db.scalars(query.order_by(ReaderHighlight.created_at)).all()
    return [
        {
            "id": row.id,
            "book_id": row.book_id,
            "chapter_id": row.chapter_id,
            "unit_id": row.unit_id,
            "color": row.color,
            "note": row.note,
            "created_at": row.created_at,
        }
        for row in rows
    ]


@router.post("/chapters/{chapter_id}/units/{unit_id}/highlight", status_code=201, response_model=HighlightOut)
def upsert_highlight(
    book_id: str,
    chapter_id: str,
    unit_id: str,
    body: HighlightIn,
    db: Session = Depends(get_db),
):
    from app.core.auth import owner_id
    from app.models.identity import ReaderHighlight

    book = require_book(db, book_id)
    chapter = _active_chapter(db, book, chapter_id)
    unit = db.get(SourceUnit, unit_id)
    if chapter is None or chapter.book_id != book_id or unit is None or unit.chapter_id != chapter_id:
        raise HTTPException(404, "Reader unit not found")
    owner = owner_id(db)
    color = body.color.strip().lower() or "blue"
    if color not in {"blue", "green", "amber"}:
        raise HTTPException(422, "Unsupported highlight color")
    existing = db.scalar(
        select(ReaderHighlight).where(
            ReaderHighlight.owner_id == owner,
            ReaderHighlight.unit_id == unit_id,
        )
    )
    if existing:
        existing.color = color
        existing.note = body.note.strip() if body.note else None
        _commit(db)
        row = existing
    else:
        row = ReaderHighlight(
            book_id=book_id,
            chapter_id=chapter_id,
            unit_id=unit_id,
            owner_id=owner,
            color=color,
            note=body.note.strip() if body.note else None,
        )
        db.add(row)
        _commit(db)
    return {
        "id": row.id,
        "book_id": row.book_id,
        "chapter_id": row.chapter_id,
        "unit_id": row.unit_id,
        "color": row.color,
        "note": row.note,
        "created_at": row.created_at,
    }


@router.delete("/units/{unit_id}/highlight", status_code=204)
def delete_highlight(
    book_id: str,
    unit_id: str,
    db: Session = Depends(get_db),
):
    from sqlalchemy import delete
    from app.core.auth import owner_id
    from app.models.identity import ReaderHighlight

    require_book(db, book_id)
    owner = owner_id(db)
    db.execute(
        delete(ReaderHighlight).where(
            ReaderHighlight.book_id == book_id,
            ReaderHighlight.owner_id == owner,
            ReaderHighlight.unit_id == unit_id,
        )
    )
    _commit(db)
