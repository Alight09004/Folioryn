import hashlib
import json
import logging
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

from app.models import Book, Chapter, DocumentBlock, IngestionJob, RetrievalChunk, SourceUnit, ExtractionRun, ExtractionPage, SourceVersion
from app.services.ingestion_index import upsert_batch, verify_ids
from app.services.document_structure import STRUCTURE_VERSION
from app.services.document_quality import classify_page_role
from app.services.document_warnings import classify_warning
from app.services.normalization import build
from app.services.parsers.base import Extraction, ExtractionError, ParsedBlock, sniff
from app.services.source_language import detect_source_language, ocr_languages_for_code
from app.services.storage import download_limited, download_to_file, object_sha256, upload_stream

LEASE_SECONDS = 90
MAX_CHARS = int(os.getenv("D1_MAX_EXTRACTED_CHARS", "10000000"))
MAX_UPLOAD_BYTES = int(os.getenv("D1_MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))
MAX_PDF_PAGES = int(os.getenv("D1_MAX_PDF_PAGES", "1000"))
MAX_EMBEDDING_TOKENS = int(os.getenv("D1_MAX_EMBEDDING_TOKENS", "6000000"))
MAX_STAGE_SECONDS = int(os.getenv("D1_MAX_STAGE_SECONDS", "3600"))
RETRYABLE = {"storage_unavailable", "index_unavailable", "database_unavailable"}
TEMP_ROOT = Path(__file__).resolve().parents[2] / "data" / "ingestion_tmp"
logger = logging.getLogger(__name__)


def _pdf_checkpointed(factory: sessionmaker, job_id: str, token: str, path: Path,
                      book_id: str, book_owner: str | None, source_hash: str) -> Extraction:
    """Persist each verified page before moving to the next; never OCR under a DB lock."""
    from app.services.ocr_pdf import extract_page, open_documents, probe_image_script
    if not book_owner:
        raise ExtractionError("owner_required", "Private OCR requires an owned book")
    deadline = time.monotonic() + MAX_STAGE_SECONDS
    native, rendered = open_documents(path)
    try:
        total = len(native.pages)
        if not 0 < total <= MAX_PDF_PAGES:
            raise ExtractionError("resource_limit", "PDF page count exceeds the configured limit")
        layout_engine = os.getenv("DOCUMENT_LAYOUT_ENGINE", "off").lower()
        if layout_engine not in {"off", "docling", "surya"}:
            raise ExtractionError("configuration_error", "Unknown optional layout engine")
        config_hash = hashlib.sha256(json.dumps({"engine": "tesseract5-pdfium2-v7",
            "dpi": os.getenv("OCR_RENDER_DPI", "180"),
            "min_conf": os.getenv("OCR_MIN_MEAN_CONFIDENCE", "45"),
            "layout_engine": layout_engine,
            "layout_runtime": os.getenv("DOCUMENT_LAYOUT_VERSION", "none")}, sort_keys=True).encode()).hexdigest()
        with factory() as db:
            job = owns(db, job_id, token)
            if not job:
                raise RuntimeError("Ingestion lease was lost")
            run = db.scalar(select(ExtractionRun).where(ExtractionRun.job_id == job_id,
                ExtractionRun.source_sha256 == source_hash,
                ExtractionRun.config_hash == config_hash).order_by(ExtractionRun.created_at.desc()).limit(1))
            if not run:
                run = ExtractionRun(id=str(uuid.uuid4()), job_id=job_id, book_id=book_id,
                    owner_id=book_owner, source_sha256=source_hash,
                    engine_version="tesseract5-pdfium2-v7", config_hash=config_hash,
                    status="processing", expected_pages=total)
                db.add(run)
            elif run.expected_pages != total or run.book_id != book_id or run.owner_id != book_owner:
                raise ExtractionError("source_mismatch", "PDF checkpoint ownership or page count changed")
            db.commit()
            run_id = run.id
        prefix = (f"users/{book_owner}/books/{book_id}" if book_owner else f"books/{book_id}")
        # Native pages provide a reliable OCR language hint, without assuming Vietnamese.
        hint = " ".join((page.extract_text() or "")[:500] for page in native.pages[:min(total, 4)])
        detected = detect_source_language(hint)
        if detected.code == "und" and total > 0 and hasattr(rendered, "__getitem__"):
            # Bounded probe on page 1 for image-only PDFs so CJK scans never fall back to eng+vie.
            from app.services.ocr_pdf import _render
            try:
                probe_img = _render(rendered, 0)
            except (TypeError, IndexError, ExtractionError):
                probe_img = None
            if probe_img is not None:
                try:
                    probed = probe_image_script(probe_img)
                finally:
                    probe_img.close()
                if probed:
                    from app.services.source_language import LanguageResult
                    detected = LanguageResult(probed, 0.85, "ocr_script_probed")
        language = ocr_languages_for_code(detected.code)
        ocr_sample = ""
        running_chars = 0
        for page_number, page in enumerate(native.pages, 1):
            if time.monotonic() > deadline:
                raise ExtractionError("resource_limit", "PDF extraction time budget was reached")
            with factory() as db:
                active = owns(db, job_id, token)
                if not active:
                    raise RuntimeError("Ingestion lease was lost")
                if active.desired_state == "cancel":
                    raise ExtractionError("canceled", "Ingestion was canceled")
                saved = db.scalar(select(ExtractionPage).where(ExtractionPage.run_id == run_id,
                                  ExtractionPage.page_number == page_number))
                db.commit()
            if saved:
                if object_sha256(saved.artifact_key) != saved.artifact_sha256:
                    raise ExtractionError("source_mismatch", "Page checkpoint artifact changed")
                record = json.loads(download_limited(saved.artifact_key, 2 * 1024 * 1024))
                running_chars += sum(len(block["text"]) for block in record["blocks"])
                if running_chars > MAX_CHARS:
                    raise ExtractionError("resource_limit", "PDF extracted text exceeds the configured limit")
                if saved.method in {"ocr", "hybrid"} and detected.code in {"und", "mul"}:
                    ocr_sample += " " + " ".join(block["text"] for block in record["blocks"]
                        if block["locator"].get("extraction_method") == "ocr")[:1600]
                    if len(ocr_sample) >= 60:
                        selected = detect_source_language(ocr_sample)
                        if selected.code not in {"und", "mul"}:
                            language = ocr_languages_for_code(selected.code)
                            detected = selected
                continue
            renew(factory, job_id, token)
            page_started = time.perf_counter()
            try:
                result = extract_page(page, rendered, page_number, language)
            finally:
                page.close()
            extraction_seconds = round(time.perf_counter() - page_started, 4)
            layout = None
            layout_seconds = 0.0
            if result.needs_review and layout_engine != "off":
                from app.services.advanced_layout import LayoutUnavailable, analyze_page
                renew(factory, job_id, token)
                layout_started = time.perf_counter()
                try:
                    layout = analyze_page(path, page_number, layout_engine)
                except LayoutUnavailable:
                    result.warnings.append(f"optional_layout_unavailable_page:{page_number}")
                layout_seconds = round(time.perf_counter() - layout_started, 4)
                if layout:
                    from app.services.document_quality import assess_text, text_agreement
                    visible = [region for region in layout["regions"] if region.get("text", "").strip()]
                    layout_text = " ".join(region["text"] for region in visible)
                    if (not layout_text and not result.blocks and
                            any(region["label"] == "picture" for region in layout["regions"])):
                        result.method = "illustration"
                        result.needs_review = False
                        result.warnings = [w for w in result.warnings if not w.startswith("unverified_image_page:")]
                        result.warnings.append(f"illustration_page:{page_number}")
                    elif len(layout_text) >= 80 and assess_text(layout_text).score >= 0.65:
                        candidates = [(text_agreement(block.text, layout_text), block)
                                      for block in result.blocks]
                        if candidates:
                            agreement, best = max(candidates, key=lambda item: item[0])
                            if agreement >= 0.72 and assess_text(best.text).score >= 0.65:
                                result.blocks = [best]
                                result.method = best.locator.get("extraction_method", "native")
                                # Docling with OCR disabled observes the same embedded
                                # text layer; agreement resolves overlap, not accuracy.
                                result.needs_review = True
                                result.warnings = [w for w in result.warnings if not w.startswith((
                                    "hybrid_reading_order_review_page:", "overlapping_text_layers_page:"))]
                                result.warnings.append(f"layout_agreement_recovered_page:{page_number}")
            running_chars += sum(len(block.text) for block in result.blocks)
            if running_chars > MAX_CHARS:
                raise ExtractionError("resource_limit", "PDF extracted text exceeds the configured limit")
            if result.method in {"ocr", "hybrid"} and detected.code in {"und", "mul"}:
                ocr_sample += " " + " ".join(block.text for block in result.blocks
                     if block.locator.get("extraction_method") == "ocr")[:1600]
                if len(ocr_sample) >= 60:
                    selected = detect_source_language(ocr_sample)
                    if selected.code not in {"und", "mul"}:
                        language = ocr_languages_for_code(selected.code)
                        detected = selected
            artifact = json.dumps({"blocks": [{"text": b.text, "kind": b.kind,
                  "locator": b.locator, "formatting": b.formatting} for b in result.blocks],
                  "source_sha256": source_hash, "config_hash": config_hash,
                  "page": page_number, "selected_method": result.method,
                  "page_role": classify_page_role(result.method, result.blocks),
                  "warnings": result.warnings, "needs_review": result.needs_review,
                  "warning_records": [{**classify_warning(warning),
                      "engine": layout_engine if warning.startswith(("layout_", "optional_layout_")) else result.method,
                      "source_sha256": source_hash,
                      "config_hash": config_hash} for warning in result.warnings],
                  "candidates": result.candidates,
                  "layout": layout,
                  "timings": {"extraction_seconds": extraction_seconds,
                              "layout_seconds": layout_seconds}},
                  ensure_ascii=False).encode("utf-8")
            if len(artifact) > 2 * 1024 * 1024:
                raise ExtractionError("resource_limit", "PDF page extraction artifact exceeds its budget")
            digest = hashlib.sha256(artifact).hexdigest()
            key = f"{prefix}/extraction/{run_id}/page-{page_number:05d}-{digest}.json"
            with tempfile.TemporaryFile() as stream:
                stream.write(artifact)
                stream.seek(0)
                upload_stream(stream, key, "application/json", digest)
            if object_sha256(key) != digest:
                raise ExtractionError("storage_unavailable", "Page checkpoint could not be verified")
            with factory() as db:
                active = owns(db, job_id, token)
                if not active:
                    raise RuntimeError("Ingestion lease was lost")
                if not db.scalar(select(ExtractionPage.id).where(ExtractionPage.run_id == run_id,
                                 ExtractionPage.page_number == page_number)):
                    db.add(ExtractionPage(id=str(uuid.uuid4()), run_id=run_id, page_number=page_number,
                        method=result.method, artifact_key=key, artifact_sha256=digest,
                        confidence=round(result.confidence) if result.confidence is not None else None,
                        needs_review=int(result.needs_review)))
                active.expected_sections = total
                active.processed_sections = page_number
                db.commit()
        with factory() as db:
            pages = db.scalars(select(ExtractionPage).where(ExtractionPage.run_id == run_id)
                              .order_by(ExtractionPage.page_number)).all()
            if len(pages) != total or any(p.page_number != i for i, p in enumerate(pages, 1)):
                raise ExtractionError("incomplete_document", "PDF page checkpoints have a gap")
        blocks, warnings = [], []
        layout_headings = []
        needs_review = False
        for entry in pages:
            data = download_limited(entry.artifact_key, 2 * 1024 * 1024)
            if hashlib.sha256(data).hexdigest() != entry.artifact_sha256:
                raise ExtractionError("source_mismatch", "Page checkpoint content changed")
            record = json.loads(data)
            blocks.extend(ParsedBlock(**item) for item in record["blocks"])
            warnings.extend(record["warnings"])
            needs_review |= record["needs_review"]
            for region in (record.get("layout") or {}).get("regions", []):
                if region.get("label") in {"section_header", "title"} and region.get("text"):
                    from app.services.document_structure import Heading
                    layout_headings.append(Heading(region["text"], entry.page_number,
                        "docling_layout", "medium"))
        if not blocks:
            raise ExtractionError("ocr_required", "No verified source text was recovered")
        with factory() as db:
            active = owns(db, job_id, token)
            if not active:
                raise RuntimeError("Ingestion lease was lost")
            db.get(ExtractionRun, run_id).status = "pages_complete"
            db.commit()
        fingerprint = hashlib.sha256((config_hash + ":" + ":".join(
            page.artifact_sha256 for page in pages)).encode()).hexdigest()
        from app.services.document_structure import pdf_outline, pdf_paragraph_breaks, structure_pdf
        outline, outline_warnings = pdf_outline(path)
        structured = structure_pdf(Extraction(blocks, total, len(pages),
            warnings + outline_warnings, needs_review,
            pipeline_fingerprint=fingerprint), outline, pdf_paragraph_breaks(path), layout_headings)
        return structured
    finally:
        native.close()
        rendered.close()


def db_now(db: Session):
    return db.scalar(select(func.now()))


def retry_ocr_required(db: Session, job: IngestionJob, owner: str) -> None:
    """Explicit recovery for a previously blocked, owner-scoped PDF without canonical content."""
    book = db.get(Book, job.book_id)
    if (not book or not owner or book.owner_id != owner or job.source_format != "pdf"
            or job.stage != "parse" or job.status != "ocr_required"
            or job.attempts >= job.max_attempts or book.normalized_storage_key
            or db.scalar(select(Chapter.id).where(Chapter.book_id == book.id).limit(1))):
        raise ValueError("OCR retry is not available for this book")
    job.status = "queued"
    job.error_code = None
    job.next_attempt_at = None
    job.desired_state = "run"
    book.status = "processing"
    book.extraction_status = "processing"
    db.commit()


def claim(factory: sessionmaker, owner: str, job_id: str | None = None) -> tuple[str, str] | None:
    with factory() as db:
        eligible = or_(and_(IngestionJob.status.in_(("queued", "waiting_retry")),
                           or_(IngestionJob.next_attempt_at.is_(None), IngestionJob.next_attempt_at <= func.now())),
                       and_(IngestionJob.status == "running", IngestionJob.lease_expires_at < func.now()))
        filters = (eligible, IngestionJob.id == job_id) if job_id else (eligible,)
        job = db.scalar(select(IngestionJob).where(*filters)
                        .order_by(IngestionJob.created_at, IngestionJob.id)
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
        if code != "canceled":
            job.attempts += 1
        job.error_code = code[:60]
        if code == "canceled":
            job.status = "canceled"
        elif code in {"ocr_required", "fixed_layout_unsupported", "drm_unsupported"}:
            job.status = code
        elif code == "needs_review":
            job.status = "needs_review"
        elif retryable and job.attempts < job.max_attempts:
            job.status = "waiting_retry"
            job.next_attempt_at = db_now(db) + timedelta(seconds=min(60, 5 * job.attempts))
        else:
            job.status = "failed"
        book.status = "failed" if job.status == "failed" else "canceled" if job.status == "canceled" else "processing"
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
        extracted = (_pdf_checkpointed(factory, job_id, token, source_path, book_id, book_owner, expected)
                     if fmt == "pdf" else _parse(source_path, fmt, progress))
        if fmt == "pdf":
            from app.services.document_structure import pdf_metadata
            detected_title, detected_author = pdf_metadata(source_path)
        else:
            detected_title = detected_author = None
        if extracted.expected_sections != extracted.processed_sections:
            raise ExtractionError("incomplete_document", "Not all source sections were processed")
        canonical = build(book_id, expected, extracted, MAX_CHARS,
                          pipeline_version=STRUCTURE_VERSION if fmt == "pdf" else "d1-nfc-v1")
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
                canonical_version=canonical.version, source_locator=json.dumps(c["locator"], ensure_ascii=False),
                document_role=c["role"], structure_confidence=c["structure_confidence"],
                translate_default=c["translate_default"])
                for c in canonical.chapters)
            db.flush()
            db.add_all(SourceUnit(id=u["id"], chapter_id=u["chapter_id"], ordinal=u["ordinal"],
                source_start=u["start"], source_end=u["end"], source_hash=u["hash"],
                canonical_version=canonical.version, source_locator=json.dumps(u["locator"], ensure_ascii=False),
                document_role=u.get("role", "main"), translate_default=u.get("translate_default", True))
                for u in canonical.units)
            db.add_all(RetrievalChunk(id=c["id"], book_id=book_id, canonical_version=canonical.version,
                chapter_id=c["chapter_id"], ordinal=c["ordinal"], source_start=c["start"],
                source_end=c["end"], source_hash=c["hash"],
                locator_json=json.dumps({"source": c["locator"], "unit_ids": c["unit_ids"]}, ensure_ascii=False))
                for c in canonical.chunks)
        book.normalized_storage_key = normalized_key
        book.normalized_sha256 = canonical.digest
        book.canonical_version = canonical.version
        version_row = db.scalar(select(SourceVersion).where(SourceVersion.book_id == book_id,
            SourceVersion.canonical_version == canonical.version))
        if not version_row:
            db.add(SourceVersion(id=str(uuid.uuid4()), book_id=book_id, owner_id=book_owner,
                canonical_version=canonical.version, original_sha256=expected,
                normalized_sha256=canonical.digest, normalized_storage_key=normalized_key,
                source_language=language.code, manifest_storage_key=manifest_key,
                detected_title=detected_title, detected_author=detected_author,
                structure_version=STRUCTURE_VERSION if fmt == "pdf" else "d1-nfc-v1",
                settings_hash=extracted.pipeline_fingerprint or hashlib.sha256(fmt.encode()).hexdigest(),
                status="prepared", chapter_count=len(canonical.chapters),
                unit_count=len(canonical.units), chunk_count=len(canonical.chunks),
                warnings_json=json.dumps(extracted.warnings), comparison_json="{}"))
        book.source_language = language.code
        if detected_title and (not book.title or book.title == Path(book.filename).stem):
            book.title = detected_title
        if detected_author and not book.author:
            book.author = detected_author
        book.extraction_status = "needs_review" if extracted.needs_review else "complete"
        book.character_count = len(canonical.text)
        book.chapter_count = len(canonical.chapters)
        job.expected_sections = extracted.expected_sections
        job.canonical_version = canonical.version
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
        version_row = db.scalar(select(SourceVersion).where(SourceVersion.book_id == book.id,
            SourceVersion.canonical_version == job.canonical_version))
        if version_row:
            version_row.status = "active"
        if book.extraction_status != "reviewed":
            book.extraction_status = "complete"
        job.lease_token = None
        job.lease_expires_at = None
        db.commit()
        if os.getenv("AUTO_TRANSLATE_ON_INGESTION", "1") == "1":
            try:
                from app.services.chapter_translation import provider_config
                from app.services.translation_jobs import create_job
                provider, _ = provider_config(for_job=True)
                rate = int(os.getenv("GEMINI_COST_RATE_MICROUSD_PER_MILLION", "0")) if provider == "gemini" else 0
                if provider != "gemini" or (os.getenv("GEMINI_API_KEY") and rate > 0):
                    create_job(
                        db,
                        book.id,
                        "Vietnamese",
                        f"auto-{book.id}-{job.canonical_version or 'v1'}",
                        int(os.getenv("PHASE_C_HARD_MAX_REQUESTS", "200")),
                        int(os.getenv("PHASE_C_HARD_MAX_TOKENS", "1000000")),
                        int(os.getenv("PHASE_C_HARD_MAX_COST_MICROUSD", "5000000")),
                        rate,
                        4,
                        3,
                        "",
                    )
            except Exception as exc:
                detail = getattr(exc, "detail", type(exc).__name__)
                logger.warning("Auto-translation enqueue skipped for book %s: %s", book.id, detail)
                db.rollback()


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
        logger.warning("Ingestion halted at stage=%s job=%s code=%s", stage, job_id, exc.code)
        _set_failure(factory, job_id, token, exc.code, exc.code in RETRYABLE)
    except Exception as exc:
        logger.exception("Ingestion failed at stage=%s job=%s: %s", stage, job_id, type(exc).__name__)
        code = "index_unavailable" if stage in {"index", "verify"} else "storage_unavailable"
        _set_failure(factory, job_id, token, code, True)


def run_once(factory: sessionmaker, owner: str, job_id: str | None = None) -> str | None:
    claimed = claim(factory, owner, job_id)
    if not claimed:
        return None
    process_claim(factory, *claimed)
    return claimed[0]
