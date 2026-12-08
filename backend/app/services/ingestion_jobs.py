"""Durable ingestion workflow; external operations run outside DB transactions."""

import hashlib
import json
import os
import tempfile
import time
import uuid
import threading
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.models import Book, Chapter, DocumentBlock, IngestionJob, RetrievalChunk, SourceUnit
from app.services.ingestion_index import upsert_batch, verify_ids
from app.services.normalization import build
from app.services.parsers.base import ExtractionError, sniff
from app.services.source_language import detect_source_language
from app.services.storage import download_limited, download_to_file, object_sha256, upload_stream

LEASE_SECONDS = 90
MAX_CHARS = int(os.getenv("D1_MAX_EXTRACTED_CHARS", "10000000"))
MAX_UPLOAD_BYTES = int(os.getenv("D1_MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))
MAX_PDF_PAGES = int(os.getenv("D1_MAX_PDF_PAGES", "1000"))
MAX_EMBEDDING_TOKENS = int(os.getenv("D1_MAX_EMBEDDING_TOKENS", "6000000"))
MAX_STAGE_SECONDS = int(os.getenv("D1_MAX_STAGE_SECONDS", "3600"))
RETRYABLE = {"storage_unavailable", "index_unavailable", "database_unavailable"}
TEMP_ROOT = Path(__file__).resolve().parents[2] / "data" / "ingestion_tmp"


def db_now(db: Session):
    return db.scalar(select(func.now()))


def claim(factory: sessionmaker, owner: str) -> tuple[str, str] | None:
    with factory() as db:
        eligible = or_(and_(IngestionJob.status.in_(("queued", "waiting_retry")),
                           or_(IngestionJob.next_attempt_at.is_(None), IngestionJob.next_attempt_at <= func.now())),
                       and_(IngestionJob.status == "running", IngestionJob.lease_expires_at < func.now()))
        job = db.scalar(select(IngestionJob).where(eligible).order_by(IngestionJob.created_at, IngestionJob.id)
                        .with_for_update(skip_locked=True).limit(1))
        if not job:
            return None
        if job.status == "running":
            job.attempts += 1
            if job.attempts >= job.max_attempts:
                job.status = "failed"
                job.error_code = "lease_expired"
                db.get(Book, job.book_id).status = "failed"
                job.lease_token = None
                job.lease_expires_at = None
                db.commit()
                return None
        token = str(uuid.uuid4())
        job.lease_owner = owner
        job.lease_token = token
        job.lease_generation += 1
        job.lease_expires_at = db_now(db) + timedelta(seconds=LEASE_SECONDS)
        job.status = "running"
        job.next_attempt_at = None
        db.commit()
        return job.id, token


def owns(db: Session, job_id: str, token: str) -> IngestionJob | None:
    job = db.scalar(select(IngestionJob).where(IngestionJob.id == job_id).with_for_update())
    if not job or job.lease_token != token or job.lease_expires_at is None:
        return None
    if job.lease_expires_at <= db_now(db):
        return None
    return job


def renew(factory: sessionmaker, job_id: str, token: str) -> None:
    with factory() as db:
        job = owns(db, job_id, token)
        if not job:
            raise RuntimeError("Ingestion lease expired")
        job.lease_expires_at = db_now(db) + timedelta(seconds=LEASE_SECONDS)
        db.commit()


@contextmanager
def heartbeat(factory: sessionmaker, job_id: str, token: str):
    stop = threading.Event()
    def pulse():
        while not stop.wait(15):
            try:
                renew(factory, job_id, token)
            except Exception:
                return  # Fencing still rejects the old worker at its next commit.
    thread = threading.Thread(target=pulse, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=1)


def _set_failure(factory: sessionmaker, job_id: str, token: str, code: str, retryable: bool):
    with factory() as db:
        job = owns(db, job_id, token)
        if not job:
            db.rollback()
            return
        book = db.get(Book, job.book_id)
        job.attempts += 1
        job.error_code = code[:60]
        if code in {"ocr_required", "fixed_layout_unsupported", "drm_unsupported"}:
            job.status = code
        elif code == "needs_review":
            job.status = "needs_review"
        elif retryable and job.attempts < job.max_attempts:
            job.status = "waiting_retry"
            job.next_attempt_at = db_now(db) + timedelta(seconds=min(60, 5 * job.attempts))
        else:
            job.status = "failed"
        book.status = "failed" if job.status == "failed" else "processing"
        book.extraction_status = job.status
        job.lease_token = None
        job.lease_expires_at = None
        db.commit()


def _parse(path: Path, source_format: str, progress=None):
    if source_format == "txt":
        from app.services.parsers.txt import extract
        return extract(path)
    if source_format == "epub":
        from app.services.parsers.epub import extract
        return extract(path, progress)
    if source_format == "pdf":
        from app.services.parsers.pdf import extract
        return extract(path, MAX_PDF_PAGES, progress)
    if source_format == "docx":
        from app.services.parsers.docx import extract
        return extract(path)
    raise ExtractionError("unsupported_format", "Unsupported source format")


def _parse_stage(factory: sessionmaker, job_id: str, token: str) -> None:
    started = time.monotonic()
    with factory() as db:
        job = owns(db, job_id, token)
        if not job:
            return
        book = db.get(Book, job.book_id)
        key, expected, filename, fmt = book.storage_key, job.original_sha256, book.filename, job.source_format
        book_id, book_owner = book.id, book.owner_id
        db.commit()
    if object_sha256(key) != expected:
        raise ExtractionError("source_mismatch", "Original R2 object identity is uncertain")
    TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="folioryn-d1-", dir=TEMP_ROOT) as directory:
        source_path = Path(directory) / "source"
        with source_path.open("w+b") as stream:
            download_to_file(key, stream, max_bytes=MAX_UPLOAD_BYTES)
            stream.seek(0)
            source_hash = hashlib.file_digest(stream, "sha256").hexdigest()
        if source_hash != expected or source_path.stat().st_size > MAX_UPLOAD_BYTES:
            raise ExtractionError("source_mismatch", "Original source hash or size changed")
        if sniff(source_path, filename) != fmt:
            raise ExtractionError("format_mismatch", "Stored file format changed")
        def progress(done: int, total: int):
            with factory() as db:
                active = owns(db, job_id, token)
                if not active:
                    raise RuntimeError("Ingestion lease was lost")
                active.expected_sections = total
                active.processed_sections = done
                db.commit()
        extracted = _parse(source_path, fmt, progress)
        if extracted.expected_sections != extracted.processed_sections:
            raise ExtractionError("incomplete_document", "Not all source sections were processed")
        canonical = build(book_id, expected, extracted, MAX_CHARS)
        language = detect_source_language(canonical.text, extracted.language)
        if language.warning:
            extracted.warnings.append(language.warning)
        estimated_tokens = sum((c["end"] - c["start"] + 1) // 2 for c in canonical.chunks)
        if estimated_tokens > MAX_EMBEDDING_TOKENS or time.monotonic() - started > MAX_STAGE_SECONDS:
            raise ExtractionError("resource_limit", "Extraction exceeds processing budget")
        text_path = Path(directory) / "normalized.txt"
        text_path.write_text(canonical.text, encoding="utf-8", newline="")
        manifest_path = Path(directory) / "manifest.json"
        manifest_path.write_text(json.dumps({
            "version": canonical.version, "original_sha256": expected, "normalized_sha256": canonical.digest,
            "blocks": canonical.blocks, "chapters": canonical.chapters, "units": canonical.units,
            "expected_sections": extracted.expected_sections, "processed_sections": extracted.processed_sections,
            "warnings": extracted.warnings, "language": language.code,
        }, ensure_ascii=False), encoding="utf-8")
        prefix = (f"users/{book_owner}/books/{book_id}" if book_owner else f"books/{book_id}")
        normalized_key = f"{prefix}/canonical/{canonical.version}/source.txt"
        manifest_key = f"{prefix}/canonical/{canonical.version}/manifest.json"
        with text_path.open("rb") as stream:
            upload_stream(stream, normalized_key, "text/plain; charset=utf-8", canonical.digest)
        with manifest_path.open("rb") as stream:
            upload_stream(stream, manifest_key, "application/json",
                          hashlib.sha256(manifest_path.read_bytes()).hexdigest())
        if object_sha256(normalized_key) != canonical.digest:
            raise ExtractionError("source_mismatch", "Normalized R2 object could not be verified")
    with factory() as db:
        job = owns(db, job_id, token)
        if not job:
            db.rollback()
            return
        book = db.get(Book, book_id)
        if job.desired_state == "cancel":
            job.status = "canceled"
            book.status = "canceled"
            job.lease_token = None
            job.lease_expires_at = None
            db.commit()
            return
        existing = db.scalar(select(func.count(Chapter.id)).where(Chapter.book_id == book_id)) or 0
        if existing and book.normalized_sha256 != canonical.digest:
            raise ExtractionError("source_conflict", "Existing source layout differs from this extraction")
        if not existing:
            db.add_all(DocumentBlock(id=b["id"], book_id=book_id, canonical_version=canonical.version,
                ordinal=b["ordinal"], kind=b["kind"], source_start=b["start"], source_end=b["end"],
                source_byte_start=b["byte_start"], source_byte_end=b["byte_end"], source_hash=b["hash"],
                locator_json=json.dumps(b["locator"], ensure_ascii=False),
                formatting_json=json.dumps(b["formatting"], ensure_ascii=False))
                for b in canonical.blocks)
            db.add_all(Chapter(id=c["id"], book_id=book_id, ordinal=c["ordinal"], title=c["title"],
                source_start=c["start"], source_end=c["end"], source_hash=c["hash"],
                source_byte_start=c["byte_start"], source_byte_end=c["byte_end"],
                canonical_version=canonical.version, source_locator=json.dumps(c["locator"], ensure_ascii=False))
                for c in canonical.chapters)
            db.flush()
            db.add_all(SourceUnit(id=u["id"], chapter_id=u["chapter_id"], ordinal=u["ordinal"],
                source_start=u["start"], source_end=u["end"], source_hash=u["hash"],
                canonical_version=canonical.version, source_locator=json.dumps(u["locator"], ensure_ascii=False))
                for u in canonical.units)
            db.add_all(RetrievalChunk(id=c["id"], book_id=book_id, canonical_version=canonical.version,
                chapter_id=c["chapter_id"], ordinal=c["ordinal"], source_start=c["start"],
                source_end=c["end"], source_hash=c["hash"],
                locator_json=json.dumps({"source": c["locator"], "unit_ids": c["unit_ids"]}, ensure_ascii=False))
                for c in canonical.chunks)
        book.normalized_storage_key = normalized_key
        book.normalized_sha256 = canonical.digest
        book.canonical_version = canonical.version
        book.source_language = language.code
        book.extraction_status = "needs_review" if extracted.needs_review else "complete"
        book.character_count = len(canonical.text)
        book.chapter_count = len(canonical.chapters)
        job.expected_sections = extracted.expected_sections
        job.processed_sections = extracted.processed_sections
        job.expected_chunks = len(canonical.chunks)
        job.extracted_characters = len(canonical.text)
        job.warning_count = len(extracted.warnings)
        job.warnings_json = json.dumps(extracted.warnings)
        job.stage = "index"
        job.status = "needs_review" if extracted.needs_review else "queued"
        job.lease_token = None
        job.lease_expires_at = None
        db.commit()


def _index_stage(factory: sessionmaker, job_id: str, token: str) -> None:
    started = time.monotonic()
    with factory() as db:
        job = owns(db, job_id, token)
        if not job:
            return
        book = db.get(Book, job.book_id)
        if not book.normalized_storage_key:
            raise ExtractionError("incomplete_document", "Normalized source is missing")
        chapters = {c.id: c.ordinal for c in db.scalars(
            select(Chapter).where(Chapter.book_id == book.id)).all()}
        chunks = db.scalars(select(RetrievalChunk).where(RetrievalChunk.book_id == book.id,
            RetrievalChunk.canonical_version == job.canonical_version)
            .order_by(RetrievalChunk.ordinal)).all()
        if len(chunks) != job.expected_chunks:
            raise ExtractionError("incomplete_document", "Retrieval chunk manifest is incomplete")
        offset = job.indexed_chunks
        db.commit()
    text = download_limited(book.normalized_storage_key, MAX_CHARS * 4).decode("utf-8")
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != book.normalized_sha256:
        raise ExtractionError("source_mismatch", "Normalized source changed")
    for start in range(offset, len(chunks), 64):
        if time.monotonic() - started > MAX_STAGE_SECONDS:
            raise ExtractionError("resource_limit", "Indexing stage time limit exceeded")
        renew(factory, job_id, token)
        batch = chunks[start:start + 64]
        upsert_batch(book, text, batch, chapters)
        with factory() as db:
            job = owns(db, job_id, token)
            if not job:
                db.rollback()
                return
            if job.desired_state == "cancel":
                job.status = "canceled"
                db.get(Book, job.book_id).status = "canceled"
                job.lease_token = None
                job.lease_expires_at = None
                db.commit()
                return
            job.indexed_chunks = max(job.indexed_chunks, start + len(batch))
            db.commit()
    with factory() as db:
        job = owns(db, job_id, token)
        if job:
            job.stage = "verify"
            job.status = "queued"
            job.lease_token = None
            job.lease_expires_at = None
            db.commit()


def _verify_stage(factory: sessionmaker, job_id: str, token: str) -> None:
    with factory() as db:
        job = owns(db, job_id, token)
        if not job:
            return
        book = db.get(Book, job.book_id)
        chunks = db.scalars(select(RetrievalChunk).where(RetrievalChunk.book_id == book.id,
            RetrievalChunk.canonical_version == job.canonical_version)
            .order_by(RetrievalChunk.ordinal)).all()
        if job.indexed_chunks != job.expected_chunks or len(chunks) != job.expected_chunks:
            raise ExtractionError("incomplete_index", "Not all retrieval chunks were indexed")
        chapters = db.scalars(select(Chapter).where(Chapter.book_id == book.id)
                              .order_by(Chapter.ordinal)).all()
        units = db.scalars(select(SourceUnit).join(Chapter).where(Chapter.book_id == book.id)
                           .order_by(Chapter.ordinal, SourceUnit.ordinal)).all()
        if not chapters or not units or chapters[0].source_start != 0 or chapters[-1].source_end != job.extracted_characters:
            raise ExtractionError("incomplete_document", "Canonical source coverage is incomplete")
        db.commit()
    text = download_limited(book.normalized_storage_key, MAX_CHARS * 4).decode("utf-8")
    if len(text) != job.extracted_characters or hashlib.sha256(text.encode()).hexdigest() != book.normalized_sha256:
        raise ExtractionError("source_mismatch", "Canonical source hash or length changed")
    for chapter in chapters:
        chapter_units = [u for u in units if u.chapter_id == chapter.id]
        if not chapter_units or chapter_units[0].source_start != chapter.source_start or (
            chapter_units[-1].source_end != chapter.source_end) or any(
                right.source_start > left.source_end for left, right in zip(chapter_units, chapter_units[1:])
            ):
            raise ExtractionError("incomplete_document", "Translation unit coverage has a gap")
        spans = [(c.source_start, c.source_end) for c in chunks if c.chapter_id == chapter.id]
        if not spans or spans[0][0] != chapter.source_start or spans[-1][1] != chapter.source_end or any(
            right[0] > left[1] for left, right in zip(spans, spans[1:])
        ):
            raise ExtractionError("incomplete_index", "Retrieval coverage has a gap")
    for start in range(0, len(chunks), 64):
        verify_ids([c.id for c in chunks[start:start + 64]])
    for index in {0, len(chunks) // 2, len(chunks) - 1}:
        c = chunks[index]
        if hashlib.sha256(text[c.source_start:c.source_end].encode()).hexdigest() != c.source_hash:
            raise ExtractionError("source_mismatch", "Retrieval sample differs from source")
    with factory() as db:
        job = owns(db, job_id, token)
        if not job:
            db.rollback()
            return
        book = db.get(Book, job.book_id)
        if job.desired_state == "cancel":
            job.status = "canceled"
            book.status = "canceled"
            job.lease_token = None
            job.lease_expires_at = None
            db.commit()
            return
        if job.expected_sections != job.processed_sections or book.extraction_status == "needs_review":
            raise ExtractionError("needs_review", "Extraction requires review before readiness")
        job.status = "ready"
        job.stage = "complete"
        book.status = "ready"
        book.chunk_count = len(chunks)
        if book.extraction_status != "reviewed":
            book.extraction_status = "complete"
        job.lease_token = None
        job.lease_expires_at = None
        db.commit()


def process_claim(factory: sessionmaker, job_id: str, token: str) -> None:
    stage = "parse"
    try:
        with factory() as db:
            job = owns(db, job_id, token)
            if not job:
                return
            if job.desired_state == "cancel":
                job.status = "canceled"
                db.get(Book, job.book_id).status = "canceled"
                job.lease_token = None
                job.lease_expires_at = None
                db.commit()
                return
            stage = job.stage
            db.commit()
        with heartbeat(factory, job_id, token):
            if stage == "parse":
                _parse_stage(factory, job_id, token)
            elif stage == "index":
                _index_stage(factory, job_id, token)
            elif stage == "verify":
                _verify_stage(factory, job_id, token)
            else:
                raise ExtractionError("invalid_stage", "Ingestion cannot continue from this stage")
    except ExtractionError as exc:
        _set_failure(factory, job_id, token, exc.code, exc.code in RETRYABLE)
    except Exception as exc:
        code = "index_unavailable" if stage in {"index", "verify"} else "storage_unavailable"
        _set_failure(factory, job_id, token, code, True)


def run_once(factory: sessionmaker, owner: str) -> str | None:
    claimed = claim(factory, owner)
    if not claimed:
        return None
    process_claim(factory, *claimed)
    return claimed[0]
