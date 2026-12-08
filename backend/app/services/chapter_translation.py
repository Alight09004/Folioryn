import hashlib
import json
import os
import re
import uuid

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (Book, Chapter, SourceUnit, ChapterSummary, TranslationRun, TranslationRevision, TranslationProposal,
                        GlossaryEntry, GlossaryRevision, CharacterFact, CharacterFactRevision)
from app.services.source_access import full_text, chapter_text
from app.services.storage import download_file
from app.services.translation import translate_text

HEADING = re.compile(r"(?im)^[ \t]*(?:chapter|chương)\s+\d+[^\r\n]*")
MAX_UNIT_CHARS = 1800
MAX_CONTEXT_CHARS = 3500


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def stable_id(book_id: str, *parts: object) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "folioryn:" + book_id + ":" + ":".join(map(str, parts))))


def segment(text: str, book_id: str) -> list[tuple[Chapter, list[SourceUnit]]]:
    starts = [match.start() for match in HEADING.finditer(text)]
    if not starts or starts[0] > 0 and text[:starts[0]].strip():
        starts.insert(0, 0)
    result = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(text)
        if not text[start:end].strip():
            continue
        ordinal = len(result) + 1
        title = text[start:end].splitlines()[0].strip()[:255] or f"Chapter {ordinal}"
        chapter_id = stable_id(book_id, "chapter", ordinal, start)
        chapter = Chapter(id=chapter_id, book_id=book_id, ordinal=ordinal, title=title,
                          source_start=start, source_end=end, source_hash=digest(text[start:end]))
        units = []
        cursor = start
        while cursor < end:
            stop = min(cursor + MAX_UNIT_CHARS, end)
            if stop < end:
                boundary = text.rfind("\n\n", cursor + MAX_UNIT_CHARS // 2, stop)
                if boundary > cursor:
                    stop = boundary + 2
                else:
                    boundary = text.rfind(" ", cursor + MAX_UNIT_CHARS // 2, stop)
                    if boundary > cursor:
                        stop = boundary + 1
            content = text[cursor:stop]
            if content.strip():
                unit_ordinal = len(units) + 1
                units.append(SourceUnit(id=stable_id(book_id, "unit", ordinal, unit_ordinal, cursor),
                                        chapter_id=chapter_id, ordinal=unit_ordinal,
                                        source_start=cursor, source_end=stop, source_hash=digest(content)))
            cursor = stop
        result.append((chapter, units))
    return result


def require_book(db: Session, book_id: str) -> Book:
    if "owner_id" in db.info:
        from app.core.auth import owned_book
        book = owned_book(db, book_id)
    else:
        book = db.get(Book, book_id)
    if book is None:
        raise HTTPException(404, "Book not found")
    if book.status != "ready":
        raise HTTPException(409, "Book is not ready")
    if not book.storage_key:
        raise HTTPException(409, "Book has no stored source file")
    return book


def source_text(book: Book) -> str:
    if book.normalized_storage_key:
        return full_text(book)
    try:
        return download_file(book.storage_key).decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(409, "Stored book is not UTF-8") from exc


def materialize(db: Session, book_id: str) -> list[Chapter]:
    book = require_book(db, book_id)
    if book.normalized_storage_key:
        existing = db.scalars(select(Chapter).where(Chapter.book_id == book_id,
            Chapter.canonical_version == book.canonical_version).order_by(Chapter.ordinal)).all()
        if not existing:
            raise HTTPException(409, "Canonical chapters are not materialized")
        return existing
    db.commit()  # Release the connection before the R2 read.
    text = source_text(book)
    expected = segment(text, book_id)
    if not expected:
        raise HTTPException(409, "Stored book is empty")
    existing = db.scalars(select(Chapter).where(Chapter.book_id == book_id,
        Chapter.canonical_version == book.canonical_version).order_by(Chapter.ordinal)).all()
    if existing:
        if [(c.id, c.source_hash) for c in existing] != [(c.id, c.source_hash) for c, _ in expected]:
            raise HTTPException(409, "Stored source changed after chapter import")
        return existing
    for chapter, units in expected:
        db.add(chapter)
        db.add_all(units)
    db.commit()
    return [chapter for chapter, _ in expected]


def memory_for(db: Session, book_id: str, chapter_ordinal: int, source: str, language: str,
               safe_context: bool = False):
    terms = db.scalars(select(GlossaryEntry).where(GlossaryEntry.book_id == book_id,
                    GlossaryEntry.target_language == language, GlossaryEntry.approval == "approved")).all()
    terms = [t for t in terms if t.source_term.casefold() in source.casefold() and
             (not safe_context or t.known_from_chapter is not None and t.known_from_chapter <= chapter_ordinal)]
    facts = db.scalars(select(CharacterFact).where(CharacterFact.book_id == book_id,
                    CharacterFact.approval == "approved", CharacterFact.valid_from <= chapter_ordinal,
                    (CharacterFact.valid_until.is_(None) | (CharacterFact.valid_until >= chapter_ordinal)))).all()
    if safe_context:
        facts = [f for f in facts if f.known_from_chapter is not None and f.known_from_chapter <= chapter_ordinal]
    # The latest approved temporal rule wins for the same named fact.
    selected = {}
    source_folded = source.casefold()
    named = {fact.character_name for fact in facts if fact.character_name.casefold() in source_folded or
             (fact.fact_kind == "alias" and fact.fact_value.casefold() in source_folded)}
    for fact in sorted(facts, key=lambda f: (f.valid_from, f.version)):
        if fact.character_name in named or (fact.fact_kind == "relationship" and fact.fact_key.casefold() in source_folded):
            selected[(fact.character_name, fact.fact_kind, fact.fact_key)] = fact
    lines = [f"TERM {t.source_term} => {t.translation} ({'locked' if t.locked else 'preferred'})" for t in terms]
    lines += [f"CHARACTER {f.character_name} {f.fact_kind}/{f.fact_key}: {f.fact_value}" for f in selected.values()]
    snapshot = {"glossary": {t.id: t.version for t in terms},
                "character": {f.id: f.version for f in selected.values()}}
    if chapter_ordinal > 1:
        book_version = db.scalar(select(Book.canonical_version).where(Book.id == book_id))
        previous_chapter = db.scalar(select(Chapter).where(Chapter.book_id == book_id,
                                                   Chapter.canonical_version == book_version,
                                                   Chapter.ordinal == chapter_ordinal - 1))
        if previous_chapter:
            summary = db.scalar(select(ChapterSummary).where(ChapterSummary.chapter_id == previous_chapter.id,
                                                              ChapterSummary.target_language == language,
                                                              ChapterSummary.approval == "approved"))
            if summary:
                lines.append("PREVIOUS CHAPTER SUMMARY: " + summary.summary[:1000])
                snapshot["chapter_summary"] = {summary.id: {"version": summary.version,
                                                             "text": summary.summary[:1000]}}
            elif safe_context:
                proposal = db.scalar(select(TranslationProposal).where(
                    TranslationProposal.chapter_id == previous_chapter.id,
                    TranslationProposal.kind == "summary",
                    TranslationProposal.source_max_chapter <= chapter_ordinal - 1,
                    TranslationProposal.status == "suggested").order_by(TranslationProposal.sequence.desc()))
                if proposal:
                    recap = json.loads(proposal.payload).get("summary", "")[:1000]
                    lines.append("UNAPPROVED WORKING RECAP (verify against source): " + recap)
                    snapshot["working_recap"] = {proposal.id: {"text": recap,
                        "source_unit_ids": json.loads(proposal.source_unit_ids)}}
    return lines, snapshot, [t for t in terms if t.locked]


def provider_config(for_job: bool = False) -> tuple[str, str]:
    # Chat and the legacy chapter endpoint retain their configured provider.
    # Durable book jobs are Gemini-first; existing rows remain pinned.
    provider = os.getenv("TRANSLATION_JOB_PROVIDER", "gemini") if for_job else os.getenv("LLM_PROVIDER", "ollama")
    provider = provider.strip().lower()
    if provider == "gemini":
        return provider, os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    if provider == "ollama":
        return provider, os.getenv("LLM_MODEL", "qwen2.5:3b")
    raise HTTPException(503, "Translation provider is not supported")


def translate_chapter(db: Session, book_id: str, chapter_id: str, language: str, max_units: int = 5) -> dict:
    book = require_book(db, book_id)
    chapter = db.get(Chapter, chapter_id)
    if chapter is None or chapter.book_id != book_id or chapter.canonical_version != book.canonical_version:
        raise HTTPException(404, "Chapter not found")
    db.commit()  # Release the connection before the R2 read.
    text = chapter_text(book, chapter) if book.normalized_storage_key else (
        source_text(book)[chapter.source_start:chapter.source_end])
    if digest(text) != chapter.source_hash:
        raise HTTPException(409, "Stored chapter source changed")
    provider, model = provider_config()
    run = db.scalar(select(TranslationRun).where(TranslationRun.chapter_id == chapter_id,
                    TranslationRun.target_language == language))
    if run is None:
        run = TranslationRun(chapter_id=chapter_id, target_language=language, provider=provider,
                             model=model, status="pending")
        db.add(run)
        db.commit()
    elif (run.provider, run.model) != (provider, model):
        raise HTTPException(409, "Configured provider/model differs from this translation run")
    units = db.scalars(select(SourceUnit).where(SourceUnit.chapter_id == chapter_id,
        SourceUnit.translate_default.is_(True)).order_by(SourceUnit.ordinal)).all()
    completed = {r.unit_id for r in db.scalars(select(TranslationRevision).where(
        TranslationRevision.run_id == run.id, TranslationRevision.status == "complete")).all()}
    pending = [unit for unit in units if unit.id not in completed][:max_units]
    for unit in pending:
        source = text[unit.source_start - chapter.source_start:unit.source_end - chapter.source_start]
        if digest(source) != unit.source_hash:
            raise HTTPException(409, "Stored translation unit changed")
        lines, snapshot, locked = memory_for(db, book_id, chapter.ordinal, source, language)
        previous = db.scalar(select(TranslationRevision).join(SourceUnit).where(
            SourceUnit.chapter_id == chapter_id, SourceUnit.ordinal == unit.ordinal - 1,
            TranslationRevision.target_language == language,
            TranslationRevision.status == "complete").order_by(TranslationRevision.revision.desc()))
        # Keep memory rules whole. Reject a unit when approved rules cannot fit.
        context = "\n".join(lines)
        if len(context) > MAX_CONTEXT_CHARS:
            raise HTTPException(409, "Approved translation memory exceeds context budget")
        if previous:
            remaining = MAX_CONTEXT_CHARS - len(context) - len("\nPREVIOUS TRANSLATION: ")
            if remaining > 0:
                context += "\nPREVIOUS TRANSLATION: " + previous.translated_text[-min(1000, remaining):]
        db.commit()  # End the read transaction before the external provider call.
        try:
            result = translate_text(source, target_lang=language, context=context,
                                    provider=run.provider, model=run.model)
            translated = result["translated_text"].strip()
            if not translated:
                raise ValueError("empty translation")
            for term in locked:
                if term.translation.casefold() not in translated.casefold():
                    raise ValueError("locked terminology missing")
            db.add(TranslationRevision(unit_id=unit.id, run_id=run.id, target_language=language,
                                       revision=1, translated_text=translated, source_hash=unit.source_hash,
                                       memory_snapshot=json.dumps(snapshot, sort_keys=True),
                                       provider=run.provider, model=run.model, status="complete"))
            run.status = "running"
            run.error_code = None
            db.commit()
            completed.add(unit.id)
        except Exception as exc:
            db.rollback()
            run = db.get(TranslationRun, run.id)
            run.status = "failed"
            run.error_code = "validation" if isinstance(exc, (ValueError, KeyError)) else "provider"
            db.commit()
            raise HTTPException(502, "Translation failed; completed units were saved") from exc
    run.status = "complete" if len(completed) == len(units) else "partial"
    run.error_code = None
    db.commit()
    return {"run_id": run.id, "chapter_id": chapter_id, "status": run.status,
            "completed_units": len(completed), "total_units": len(units),
            "provider": run.provider, "model": run.model}
