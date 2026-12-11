"""Reviewable PDF source candidates; active Book source is never changed here."""

import hashlib
import json
import os
import tempfile
import time
import uuid
import unicodedata
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
import threading

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.models import (Book, Chapter, ChapterSummary, CharacterFact, GlossaryEntry, DocumentBlock, ExtractionPage,
                        ExtractionReviewDecision,
                        ExtractionRun, IngestionJob, RetrievalChunk, SourceReprocessJob,
                        SourceUnit, SourceVersion, TranslationJob, TranslationRevision)
from app.services.document_structure import STRUCTURE_VERSION, pdf_outline, pdf_paragraph_breaks, pdf_metadata, structure_pdf
from app.services.document_quality import classify_page_role
from app.services.document_warnings import classify_warning
from app.services.ingestion_index import upsert_batch, verify_ids
from app.services.normalization import build, sha
from app.services.parsers.base import Extraction, ExtractionError, ParsedBlock
from app.services.source_language import detect_source_language
from app.services.storage import download_limited, download_to_file, object_sha256, upload_stream

LEASE_SECONDS = 90
MAX_ORIGINAL = int(os.getenv("D1_MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))
MAX_TEXT = int(os.getenv("D1_MAX_EXTRACTED_CHARS", "10000000"))
TEMP_ROOT = Path(__file__).resolve().parents[2] / "data" / "reprocess_tmp"


def now(db: Session):
    return db.scalar(select(func.now()))


def owns(db: Session, job_id: str, token: str) -> SourceReprocessJob | None:
    job = db.scalar(select(SourceReprocessJob).where(SourceReprocessJob.id == job_id).with_for_update())
    if not job or job.lease_token != token or not job.lease_expires_at or job.lease_expires_at <= now(db):
        return None
    return job


def claim(factory: sessionmaker) -> tuple[str, str] | None:
    with factory() as db:
        job = db.scalar(select(SourceReprocessJob).where(or_(
            SourceReprocessJob.status == "queued",
            (SourceReprocessJob.status == "running") & (SourceReprocessJob.lease_expires_at < func.now())
        )).order_by(SourceReprocessJob.created_at, SourceReprocessJob.id).with_for_update(skip_locked=True).limit(1))
        if not job:
            return None
        if job.attempts >= 3:
            job.status = "failed"
            job.error_code = "retry_limit"
            db.commit()
            return None
        token = str(uuid.uuid4())
        job.lease_token = token
        job.lease_expires_at = now(db) + timedelta(seconds=LEASE_SECONDS)
        job.attempts += 1
        job.status = "running"
        db.commit()
        return job.id, token


def renew(factory: sessionmaker, job_id: str, token: str) -> None:
    with factory() as db:
        job = owns(db, job_id, token)
        if not job:
            raise RuntimeError("Reprocessing lease was lost")
        if job.cancel_requested:
            job.status = "canceled"
            job.lease_token = None
            job.lease_expires_at = None
            db.commit()
            raise ExtractionError("canceled", "Reprocessing was canceled")
        job.lease_expires_at = now(db) + timedelta(seconds=LEASE_SECONDS)
        db.commit()


@contextmanager
def heartbeat(factory: sessionmaker, job_id: str, token: str):
    stop = threading.Event()
    def pulse():
        while not stop.wait(15):
            try:
                renew(factory, job_id, token)
            except Exception:
                return
    thread = threading.Thread(target=pulse, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=1)


def _pages(db: Session, book: Book) -> tuple[ExtractionRun, list[ExtractionPage]]:
    run = db.scalar(select(ExtractionRun).where(ExtractionRun.book_id == book.id,
        ExtractionRun.owner_id == book.owner_id,
        ExtractionRun.source_sha256 == book.original_sha256,
        ExtractionRun.status == "pages_complete")
        .order_by(ExtractionRun.created_at.desc()).limit(1))
    if not run:
        raise ExtractionError("checkpoints_unavailable", "Verified page checkpoints are unavailable")
    pages = db.scalars(select(ExtractionPage).where(ExtractionPage.run_id == run.id)
                       .order_by(ExtractionPage.page_number)).all()
    if len(pages) != run.expected_pages or any(p.page_number != i for i, p in enumerate(pages, 1)):
        raise ExtractionError("incomplete_document", "Page checkpoints have a gap")
    return run, pages


def _write_object(data: bytes, key: str, content_type: str) -> None:
    from io import BytesIO
    digest = hashlib.sha256(data).hexdigest()
    upload_stream(BytesIO(data), key, content_type, digest)
    if object_sha256(key) != digest:
        raise ExtractionError("storage_unavailable", "Candidate artifact could not be verified")


def _review_decisions(db: Session, book: Book) -> dict[tuple[int, str], ExtractionReviewDecision]:
    """Latest append-only decision for each exact page artifact across runs."""
    rows = db.scalars(select(ExtractionReviewDecision).join(ExtractionRun).where(
        ExtractionRun.book_id == book.id,
        ExtractionRun.owner_id == book.owner_id,
        ExtractionRun.source_sha256 == book.original_sha256,
        ExtractionReviewDecision.owner_id == book.owner_id)
        .order_by(ExtractionReviewDecision.created_at,
                  ExtractionReviewDecision.id)).all()
    return {(row.page_number, row.artifact_sha256): row for row in rows}


def _recover_pages(factory: sessionmaker, job_id: str, token: str, path: Path,
                   book_id: str, owner_id: str, ingestion_job_id: str,
                   original_hash: str) -> None:
    """Build a separate, resumable page run; never alter an old checkpoint."""
    from app.services.ocr_pdf import extract_page, open_documents, probe_image_script, _render
    from app.services.source_language import ocr_languages_for_code
    native, rendered = open_documents(path)
    try:
        total = len(native.pages)
        config_hash = sha("source-recovery-v2:" + STRUCTURE_VERSION + ":" +
            os.getenv("OCR_RENDER_DPI", "180") + ":" + os.getenv("OCR_MIN_MEAN_CONFIDENCE", "45"))
        with factory() as db:
            if not owns(db, job_id, token):
                raise RuntimeError("Reprocessing lease was lost")
            run = db.scalar(select(ExtractionRun).where(ExtractionRun.job_id == ingestion_job_id,
                ExtractionRun.source_sha256 == original_hash,
                ExtractionRun.config_hash == config_hash).order_by(ExtractionRun.created_at.desc()).limit(1))
            if not run:
                run = ExtractionRun(id=str(uuid.uuid4()), job_id=ingestion_job_id,
                    book_id=book_id, owner_id=owner_id, source_sha256=original_hash,
                    engine_version="source-recovery-v2", config_hash=config_hash,
                    status="processing", expected_pages=total)
                db.add(run)
            elif run.expected_pages != total or run.owner_id != owner_id:
                raise ExtractionError("source_mismatch", "Recovery checkpoint identity changed")
            db.commit()
            run_id = run.id
            reusable = db.scalars(select(ExtractionPage).join(ExtractionRun).where(
                ExtractionRun.book_id == book_id,
                ExtractionRun.owner_id == owner_id,
                ExtractionRun.source_sha256 == original_hash,
                ExtractionRun.status == "pages_complete",
                ExtractionRun.id != run_id).order_by(ExtractionRun.created_at.desc())).all()
            reusable_by_page = {}
            for old_page in reusable:
                reusable_by_page.setdefault(old_page.page_number, old_page)
            book = db.get(Book, book_id)
            reviewed = set(_review_decisions(db, book))
        hints = []
        for hint_page in native.pages[:min(total, 40)]:
            snippet = (hint_page.extract_text() or "")[:500]
            if len(snippet) >= 100:
                hints.append(snippet)
            if len(hints) >= 5:
                break
        detected = detect_source_language(" ".join(hints))
        if detected.code == "und" and total:
            try:
                probe = _render(rendered, 0)
            except ExtractionError:
                probe = None
            script = None
            if probe is not None:
                try:
                    script = probe_image_script(probe)
                finally:
                    probe.close()
            if script:
                from app.services.source_language import LanguageResult
                detected = LanguageResult(script, 0.85, "ocr_script_probed")
        language = ocr_languages_for_code(detected.code)
        prefix = f"users/{owner_id}/books/{book_id}/extraction/{run_id}"
        for number, page in enumerate(native.pages, 1):
            renew(factory, job_id, token)
            with factory() as db:
                saved = db.scalar(select(ExtractionPage).where(ExtractionPage.run_id == run_id,
                    ExtractionPage.page_number == number))
            if saved:
                if object_sha256(saved.artifact_key) != saved.artifact_sha256:
                    raise ExtractionError("source_mismatch", "Recovery page artifact changed")
                page.close()
                continue
            prior = reusable_by_page.get(number)
            if prior and ((prior.method == "native" and not prior.needs_review) or
                          (number, prior.artifact_sha256) in reviewed):
                raw_prior = download_limited(prior.artifact_key, 2 * 1024 * 1024)
                if hashlib.sha256(raw_prior).hexdigest() != prior.artifact_sha256:
                    raise ExtractionError("source_mismatch", "Reusable page artifact changed")
                old_warnings = json.loads(raw_prior).get("warnings", [])
                if (number, prior.artifact_sha256) in reviewed or not any(warning.startswith(("hybrid_reading_order_review",
                        "overlapping_text_layers", "unreliable_text_layer",
                        "low_ocr_confidence")) for warning in old_warnings):
                    with factory() as db:
                        if not owns(db, job_id, token):
                            raise RuntimeError("Reprocessing lease was lost")
                        if not db.scalar(select(ExtractionPage.id).where(
                                ExtractionPage.run_id == run_id,
                                ExtractionPage.page_number == number)):
                            db.add(ExtractionPage(id=str(uuid.uuid4()), run_id=run_id,
                                page_number=number, method=prior.method,
                                artifact_key=prior.artifact_key,
                                artifact_sha256=prior.artifact_sha256,
                                confidence=prior.confidence,
                                needs_review=prior.needs_review))
                        db.commit()
                    page.close()
                    continue
            started = time.perf_counter()
            try:
                result = extract_page(page, rendered, number, language)
            finally:
                page.close()
            artifact = json.dumps({"blocks": [{"text": b.text, "kind": b.kind,
                "locator": b.locator, "formatting": b.formatting} for b in result.blocks],
                "source_sha256": original_hash, "config_hash": config_hash,
                "page": number, "selected_method": result.method,
                "page_role": classify_page_role(result.method, result.blocks),
                "warnings": result.warnings, "needs_review": result.needs_review,
                "warning_records": [{**classify_warning(warning),
                    "engine": result.method, "source_sha256": original_hash,
                    "config_hash": config_hash} for warning in result.warnings],
                "candidates": result.candidates,
                "timings": {"extraction_seconds": round(time.perf_counter() - started, 4)}},
                ensure_ascii=False).encode("utf-8")
            if len(artifact) > 2 * 1024 * 1024:
                raise ExtractionError("resource_limit", "Recovery page artifact exceeds budget")
            digest = hashlib.sha256(artifact).hexdigest()
            key = f"{prefix}/page-{number:05d}-{digest}.json"
            _write_object(artifact, key, "application/json")
            with factory() as db:
                if not owns(db, job_id, token):
                    raise RuntimeError("Reprocessing lease was lost")
                if not db.scalar(select(ExtractionPage.id).where(
                        ExtractionPage.run_id == run_id, ExtractionPage.page_number == number)):
                    db.add(ExtractionPage(id=str(uuid.uuid4()), run_id=run_id,
                        page_number=number, method=result.method, artifact_key=key,
                        artifact_sha256=digest, confidence=round(result.confidence)
                        if result.confidence is not None else None,
                        needs_review=int(result.needs_review)))
                db.commit()
        with factory() as db:
            if not owns(db, job_id, token):
                raise RuntimeError("Reprocessing lease was lost")
            numbers = db.scalars(select(ExtractionPage.page_number).where(
                ExtractionPage.run_id == run_id).order_by(ExtractionPage.page_number)).all()
            if numbers != list(range(1, total + 1)):
                raise ExtractionError("incomplete_document", "Recovery page checkpoints have a gap")
            db.get(ExtractionRun, run_id).status = "pages_complete"
            db.commit()
    finally:
        native.close()
        rendered.close()


def _prepare(factory: sessionmaker, job_id: str, token: str) -> str:
    with factory() as db:
        job = owns(db, job_id, token)
        if not job:
            raise RuntimeError("Reprocessing lease was lost")
        if job.cancel_requested:
            raise ExtractionError("canceled", "Reprocessing was canceled")
        book = db.get(Book, job.book_id)
        if not book or book.owner_id != job.owner_id or book.original_sha256 != job.original_sha256:
            raise ExtractionError("source_mismatch", "Original source identity changed")
        if book.source_format != "pdf" or not book.storage_key or not book.canonical_version:
            raise ExtractionError("unsupported_format", "Only checkpointed PDF books can be reprocessed")
        run, pages = _pages(db, book)
        decisions = _review_decisions(db, book)
        recover_pages = (book.extraction_status == "needs_review" and
                         run.engine_version != "source-recovery-v2")
        ingestion_job_id = run.job_id
        book_id, owner_id, key, original_hash = book.id, book.owner_id, book.storage_key, book.original_sha256
        page_refs = [(p.page_number, p.artifact_key, p.artifact_sha256) for p in pages]
        db.commit()
    if object_sha256(key) != original_hash:
        raise ExtractionError("source_mismatch", "Private original hash changed")
    TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="folioryn-source-", dir=TEMP_ROOT) as directory:
        path = Path(directory) / "original.pdf"
        with path.open("wb") as stream:
            download_to_file(key, stream, max_bytes=MAX_ORIGINAL)
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != original_hash:
                raise ExtractionError("source_mismatch", "Downloaded original hash changed")
        if recover_pages:
            _recover_pages(factory, job_id, token, path, book_id, owner_id,
                           ingestion_job_id, original_hash)
            with factory() as db:
                current = db.get(Book, book_id)
                run, pages = _pages(db, current)
                page_refs = [(p.page_number, p.artifact_key, p.artifact_sha256) for p in pages]
                decisions = _review_decisions(db, current)
        outline, outline_warnings = pdf_outline(path)
        layout = pdf_paragraph_breaks(path)
        detected_title, detected_author = pdf_metadata(path)
        blocks = []
        artifact_hashes = []
        warnings = list(outline_warnings)
        reviewed_pages = []
        unresolved = {page.page_number for page in pages if page.needs_review or page.method == "uncertain"}
        for number, artifact_key, artifact_hash in page_refs:
            renew(factory, job_id, token)
            data = download_limited(artifact_key, 2 * 1024 * 1024)
            if hashlib.sha256(data).hexdigest() != artifact_hash:
                raise ExtractionError("source_mismatch", "Page checkpoint artifact changed")
            record = json.loads(data)
            decision = decisions.get((number, artifact_hash))
            if decision:
                corrected = download_limited(decision.corrected_key, 2 * 1024 * 1024)
                if hashlib.sha256(corrected).hexdigest() != decision.corrected_sha256:
                    raise ExtractionError("source_mismatch", "Page correction artifact changed")
                correction = json.loads(corrected)
                if correction.get("original_artifact_sha256") != artifact_hash:
                    raise ExtractionError("source_mismatch", "Page correction references different evidence")
                action = correction.get("action", "transcribe")
                if action == "confirm_nontext" and correction.get("role") in {
                        "illustration", "blank", "back_matter"} and not correction.get("text"):
                    warnings.append(f"nontext_page_reviewed_page:{number}")
                elif action == "transcribe" and correction.get("text", "").strip():
                    blocks.append(ParsedBlock(correction["text"], "paragraph",
                        {"format": "pdf", "page": number, "extraction_method": "human_transcription"}))
                    warnings.append(f"human_transcription_reviewed_page:{number}")
                else:
                    raise ExtractionError("source_mismatch", "Page review decision is invalid")
                reviewed_pages.append({"page": number, "action": action,
                    "role": correction.get("role"), "decision_id": decision.id,
                    "artifact_sha256": artifact_hash})
                artifact_hashes.append(decision.corrected_sha256)
            else:
                if number in unresolved:
                    warnings.append(f"page_extraction_unresolved_page:{number}")
                blocks.extend(ParsedBlock(**item) for item in record["blocks"])
                warnings.extend(record.get("warnings", []))
                artifact_hashes.append(artifact_hash)
        fingerprint = sha(STRUCTURE_VERSION + ":" + ":".join(artifact_hashes))
        extracted = structure_pdf(Extraction(blocks, len(page_refs), len(page_refs),
            warnings, False, pipeline_fingerprint=fingerprint), outline, layout)
        canonical = build(book_id, original_hash, extracted, MAX_TEXT,
                          pipeline_version=STRUCTURE_VERSION)
        compact = lambda value: "".join(ch for ch in unicodedata.normalize("NFC", value) if not ch.isspace())
        if compact("".join(block.text for block in blocks)) != compact(canonical.text):
            raise ExtractionError("incomplete_document", "Candidate source lost extracted characters")
        language = detect_source_language(canonical.text)
        prefix = f"users/{owner_id}/books/{book_id}/canonical/{canonical.version}"
        source_key, manifest_key = prefix + "/source.txt", prefix + "/manifest.json"
        manifest = {"version": canonical.version, "original_sha256": original_hash,
            "normalized_sha256": canonical.digest, "structure_version": STRUCTURE_VERSION,
            "blocks": canonical.blocks, "chapters": canonical.chapters,
            "units": canonical.units, "chunks": canonical.chunks,
            "warnings": extracted.warnings,
            "reviewed_pages": reviewed_pages,
            "warning_records": [{**classify_warning(warning),
                "source_version": canonical.version} for warning in extracted.warnings],
            "source_language": language.code}
        _write_object(canonical.text.encode("utf-8"), source_key, "text/plain; charset=utf-8")
        _write_object(json.dumps(manifest, ensure_ascii=False).encode("utf-8"),
                      manifest_key, "application/json")
    with factory() as db:
        job = owns(db, job_id, token)
        if not job:
            raise RuntimeError("Reprocessing lease was lost")
        existing = db.scalar(select(SourceVersion).where(SourceVersion.book_id == book_id,
            SourceVersion.canonical_version == canonical.version))
        if existing:
            if (existing.normalized_sha256 != canonical.digest or
                    existing.original_sha256 != original_hash):
                raise ExtractionError("source_mismatch", "Candidate version identity conflicts")
            job.version_id = existing.id
            job.stage = "review" if existing.status == "needs_review" else "complete" if existing.status in {"ready", "active", "historical"} else "index"
            job.status = "needs_review" if existing.status == "needs_review" else "ready" if job.stage == "complete" else "queued"
            job.attempts = 0
            job.lease_token = None
            job.lease_expires_at = None
            db.commit()
            return existing.id
        old = db.get(Book, book_id)
        old_chapters = db.scalars(select(Chapter).where(Chapter.book_id == book_id,
            Chapter.canonical_version == old.canonical_version).order_by(Chapter.ordinal)).all()
        old_units = db.scalars(select(SourceUnit).join(Chapter).where(Chapter.book_id == book_id,
            Chapter.canonical_version == old.canonical_version)).all()
        old_hashes: dict[str, list[SourceUnit]] = {}
        for unit in old_units:
            old_hashes.setdefault(unit.source_hash, []).append(unit)
        new_hashes: dict[str, list[dict]] = {}
        for unit in canonical.units:
            new_hashes.setdefault(unit["hash"], []).append(unit)
        exact_unit_map = {prior[0].id: new_hashes[digest][0]["id"]
            for digest, prior in old_hashes.items()
            if len(prior) == 1 and len(new_hashes.get(digest, [])) == 1}
        old_blocks = db.scalars(select(DocumentBlock).where(DocumentBlock.book_id == book_id,
            DocumentBlock.canonical_version == old.canonical_version)).all()
        def pages(start, end, source_blocks):
            return {json.loads(block.locator_json).get("page") for block in source_blocks
                    if block.source_start < end and block.source_end > start}
        def new_pages(start, end):
            return {block["locator"].get("page") for block in canonical.blocks
                    if block["start"] < end and block["end"] > start}
        chapter_map = {chapter.id: [candidate["id"] for candidate in canonical.chapters
            if pages(chapter.source_start, chapter.source_end, old_blocks) &
               new_pages(candidate["start"], candidate["end"])]
            for chapter in old_chapters}
        scoped_memory = (db.scalar(select(func.count(GlossaryEntry.id)).where(
            GlossaryEntry.book_id == book_id, GlossaryEntry.approval == "approved",
            GlossaryEntry.known_from_chapter.is_not(None))) or 0) + (
            db.scalar(select(func.count(CharacterFact.id)).where(
                CharacterFact.book_id == book_id, CharacterFact.approval == "approved")) or 0)
        old_revision_count = db.scalar(select(func.count(TranslationRevision.id)).join(SourceUnit).join(Chapter).where(
            Chapter.book_id == book_id, Chapter.canonical_version == old.canonical_version)) or 0
        old_recap_count = db.scalar(select(func.count(ChapterSummary.id)).join(Chapter).where(
            Chapter.book_id == book_id, Chapter.canonical_version == old.canonical_version)) or 0
        old_citation_spans = db.scalar(select(func.count(RetrievalChunk.id)).where(
            RetrievalChunk.book_id == book_id,
            RetrievalChunk.canonical_version == old.canonical_version)) or 0
        comparison = {"old_version": old.canonical_version,
            "old_chapters": len(old_chapters), "candidate_chapters": len(canonical.chapters),
            "old_units": len(old_units), "candidate_units": len(canonical.units),
            "exact_unit_mapping": exact_unit_map, "chapter_page_overlap_mapping": chapter_map,
            "source_hash_matches": len(exact_unit_map),
            "historical_translation_revisions": old_revision_count,
            "historical_recaps": old_recap_count,
            "historical_retrieval_spans": old_citation_spans,
            "translations_require_review": bool(old_revision_count),
            "memory_chapter_scopes_require_review": bool(scoped_memory),
            "approved_scoped_memory_count": scoped_memory}
        review_required = any(w.startswith(("page_extraction_unresolved",
            "semantic_chapters_unverified",
            "outline_heading_not_visible", "outline_entry_unreliable"))
            for w in extracted.warnings)
        version = SourceVersion(id=str(uuid.uuid4()), book_id=book_id, owner_id=owner_id,
            canonical_version=canonical.version, original_sha256=original_hash,
            normalized_sha256=canonical.digest, normalized_storage_key=source_key,
            source_language=language.code,
            detected_title=detected_title, detected_author=detected_author,
            manifest_storage_key=manifest_key, structure_version=STRUCTURE_VERSION,
            settings_hash=fingerprint, status="needs_review" if review_required else "prepared",
            chapter_count=len(canonical.chapters),
            unit_count=len(canonical.units), chunk_count=len(canonical.chunks),
            warnings_json=json.dumps(extracted.warnings), comparison_json=json.dumps(comparison))
        db.add(version)
        db.add_all(DocumentBlock(id=b["id"], book_id=book_id, canonical_version=canonical.version,
            ordinal=b["ordinal"], kind=b["kind"], source_start=b["start"], source_end=b["end"],
            source_byte_start=b["byte_start"], source_byte_end=b["byte_end"],
            source_hash=b["hash"], locator_json=json.dumps(b["locator"]),
            formatting_json=json.dumps(b["formatting"])) for b in canonical.blocks)
        db.add_all(Chapter(id=c["id"], book_id=book_id, ordinal=c["ordinal"], title=c["title"],
            source_start=c["start"], source_end=c["end"], source_hash=c["hash"],
            source_byte_start=c["byte_start"], source_byte_end=c["byte_end"],
            canonical_version=canonical.version, source_locator=json.dumps(c["locator"]),
            document_role=c["role"], structure_confidence=c["structure_confidence"],
            translate_default=c["translate_default"]) for c in canonical.chapters)
        db.flush()
        db.add_all(SourceUnit(id=u["id"], chapter_id=u["chapter_id"], ordinal=u["ordinal"],
            source_start=u["start"], source_end=u["end"], source_hash=u["hash"],
            canonical_version=canonical.version, source_locator=json.dumps(u["locator"]),
            document_role=u["role"], translate_default=u["translate_default"])
            for u in canonical.units)
        db.add_all(RetrievalChunk(id=c["id"], book_id=book_id, canonical_version=canonical.version,
            chapter_id=c["chapter_id"], ordinal=c["ordinal"], source_start=c["start"],
            source_end=c["end"], source_hash=c["hash"],
            locator_json=json.dumps({"source": c["locator"], "unit_ids": c["unit_ids"],
                                     "role": c["role"]})) for c in canonical.chunks)
        job.version_id = version.id
        job.stage = "review" if review_required else "index"
        job.status = "needs_review" if review_required else "queued"
        job.attempts = 0
        job.lease_token = None
        job.lease_expires_at = None
        db.commit()
        return version.id


def _index(factory: sessionmaker, job_id: str, token: str) -> None:
    with factory() as db:
        job = owns(db, job_id, token)
        if not job or not job.version_id:
            raise RuntimeError("Reprocessing lease was lost")
        if job.cancel_requested:
            raise ExtractionError("canceled", "Reprocessing was canceled")
        version = db.get(SourceVersion, job.version_id)
        book = db.get(Book, job.book_id)
        chunks = db.scalars(select(RetrievalChunk).where(RetrievalChunk.book_id == book.id,
            RetrievalChunk.canonical_version == version.canonical_version)
            .order_by(RetrievalChunk.ordinal)).all()
        chapters = {c.id: c.ordinal for c in db.scalars(select(Chapter).where(
            Chapter.book_id == book.id, Chapter.canonical_version == version.canonical_version)).all()}
        if len(chunks) != version.chunk_count or len(chapters) != version.chapter_count:
            raise ExtractionError("incomplete_document", "Candidate rows are incomplete")
        ordered_chapters = db.scalars(select(Chapter).where(Chapter.book_id == book.id,
            Chapter.canonical_version == version.canonical_version).order_by(Chapter.ordinal)).all()
        units = db.scalars(select(SourceUnit).join(Chapter).where(
            Chapter.book_id == book.id, Chapter.canonical_version == version.canonical_version)
            .order_by(Chapter.ordinal, SourceUnit.ordinal)).all()
        if len(units) != version.unit_count or not ordered_chapters or ordered_chapters[0].source_start != 0:
            raise ExtractionError("incomplete_document", "Candidate units are incomplete")
        key, expected = version.normalized_storage_key, version.normalized_sha256
        db.commit()
    text = download_limited(key, MAX_TEXT * 4).decode("utf-8")
    if sha(text) != expected:
        raise ExtractionError("source_mismatch", "Candidate canonical source changed")
    if ordered_chapters[-1].source_end != len(text):
        raise ExtractionError("incomplete_document", "Candidate chapter coverage is incomplete")
    if any(text[left.source_end:right.source_start].strip() or
           right.source_start < left.source_end for left, right in zip(ordered_chapters, ordered_chapters[1:])):
        raise ExtractionError("incomplete_document", "Candidate chapters overlap or omit content")
    for chapter in ordered_chapters:
        chapter_units = [unit for unit in units if unit.chapter_id == chapter.id]
        chapter_chunks = [chunk for chunk in chunks if chunk.chapter_id == chapter.id]
        for spans in (chapter_units, chapter_chunks):
            if not spans or spans[0].source_start != chapter.source_start or spans[-1].source_end != chapter.source_end or any(
                right.source_start > left.source_end for left, right in zip(spans, spans[1:])):
                raise ExtractionError("incomplete_document", "Candidate source coverage has a gap")
        if sha(text[chapter.source_start:chapter.source_end]) != chapter.source_hash:
            raise ExtractionError("source_mismatch", "Candidate chapter hash differs")
    for item in units + chunks:
        if sha(text[item.source_start:item.source_end]) != item.source_hash:
            raise ExtractionError("source_mismatch", "Candidate passage hash differs")
    for start in range(0, len(chunks), 64):
        renew(factory, job_id, token)
        upsert_batch(book, text, chunks[start:start + 64], chapters)
    for start in range(0, len(chunks), 64):
        verify_ids([chunk.id for chunk in chunks[start:start + 64]])
    with factory() as db:
        job = owns(db, job_id, token)
        if not job:
            raise RuntimeError("Reprocessing lease was lost")
        db.get(SourceVersion, job.version_id).status = "ready"
        job.status, job.stage = "ready", "complete"
        job.lease_token = None
        job.lease_expires_at = None
        db.commit()


def process_claim(factory: sessionmaker, job_id: str, token: str) -> None:
    try:
        with factory() as db:
            job = owns(db, job_id, token)
            if not job:
                return
            stage = job.stage
            db.commit()
        with heartbeat(factory, job_id, token):
            if stage == "prepare":
                _prepare(factory, job_id, token)
            elif stage == "index":
                _index(factory, job_id, token)
    except Exception as exc:
        code = exc.code if isinstance(exc, ExtractionError) else "reprocessing_failed"
        with factory() as db:
            job = owns(db, job_id, token)
            if job:
                job.error_code = code
                job.status = "canceled" if code == "canceled" else "failed" if job.attempts >= 3 or code in {
                    "source_mismatch", "needs_review", "unsupported_format", "incomplete_document"} else "queued"
                job.lease_token = None
                job.lease_expires_at = None
                db.commit()


def activate(db: Session, book_id: str, version_id: str, owner_id: str,
             expected_active_version: str) -> SourceVersion:
    """Short fenced pointer switch; caller must preverify all vector IDs."""
    book = db.scalar(select(Book).where(Book.id == book_id, Book.owner_id == owner_id)
                     .with_for_update())
    if not book:
        raise HTTPException(404, "Book not found")
    version = db.scalar(select(SourceVersion).where(SourceVersion.id == version_id,
        SourceVersion.book_id == book_id, SourceVersion.owner_id == owner_id).with_for_update())
    if not version:
        raise HTTPException(404, "Source version not found")
    if book.canonical_version != expected_active_version:
        raise HTTPException(409, "The active source changed; review the comparison again")
    if version.status != "ready" or version.original_sha256 != book.original_sha256:
        raise HTTPException(409, "Candidate source is not verified")
    active_jobs = db.scalar(select(func.count(TranslationJob.id)).where(
        TranslationJob.book_id == book_id,
        TranslationJob.status.in_(("queued", "running", "waiting_retry", "paused", "awaiting_fallback_approval")))) or 0
    ingestion = db.scalar(select(func.count(IngestionJob.id)).where(IngestionJob.book_id == book_id,
        IngestionJob.status.in_(("queued", "running", "waiting_retry", "needs_review")))) or 0
    if active_jobs or ingestion:
        raise HTTPException(409, "Finish or cancel active jobs before changing the source")
    scoped_memory = (db.scalar(select(func.count(GlossaryEntry.id)).where(
        GlossaryEntry.book_id == book_id, GlossaryEntry.approval == "approved",
        GlossaryEntry.known_from_chapter.is_not(None))) or 0) + (
        db.scalar(select(func.count(CharacterFact.id)).where(
            CharacterFact.book_id == book_id, CharacterFact.approval == "approved")) or 0)
    if scoped_memory:
        raise HTTPException(409, "Approved chapter-scoped memory needs remapping before activation")
    if db.scalar(select(func.count(SourceUnit.id)).join(Chapter).where(
        Chapter.book_id == book_id, Chapter.canonical_version == version.canonical_version)) != version.unit_count:
        raise HTTPException(409, "Candidate source units are incomplete")
    if db.scalar(select(func.count(RetrievalChunk.id)).where(
        RetrievalChunk.book_id == book_id, RetrievalChunk.canonical_version == version.canonical_version)) != version.chunk_count:
        raise HTTPException(409, "Candidate retrieval chunks are incomplete")
    prior = db.scalar(select(SourceVersion).where(SourceVersion.book_id == book_id,
        SourceVersion.canonical_version == expected_active_version).with_for_update())
    if prior:
        prior.status = "historical"
    version.status = "active"
    book.canonical_version = version.canonical_version
    book.normalized_sha256 = version.normalized_sha256
    book.normalized_storage_key = version.normalized_storage_key
    book.source_language = version.source_language
    if version.detected_title and (not book.title or book.title == Path(book.filename).stem):
        book.title = version.detected_title
    if version.detected_author and not book.author:
        book.author = version.detected_author
    book.chapter_count = version.chapter_count
    book.chunk_count = version.chunk_count
    book.character_count = max((end or 0) for end in db.scalars(select(Chapter.source_end).where(
        Chapter.book_id == book_id, Chapter.canonical_version == version.canonical_version)).all())
    db.commit()
    return version
