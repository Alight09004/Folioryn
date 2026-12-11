import hashlib
import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, UploadFile, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.auth import owner_id, owned_book
from app.models import (Book, Chapter, DocumentBlock, IngestionJob, SourceUnit,
                        ExtractionRun, ExtractionPage, ExtractionReviewDecision,
                        SourceVersion, SourceReprocessJob, RetrievalChunk)
from app.services.parsers.base import ExtractionError, sniff
from app.services.ingestion_jobs import retry_ocr_required
from app.services.source_access import chapter_text, unit_text
from app.services.storage import object_sha256, upload_stream, download_range, download_limited
from app.services.document_warnings import classify_warning, summarize_warnings


def private_development_only():
    if os.getenv("PHASE_D1_PRIVATE_ENABLED") != "1":
        raise HTTPException(503, "Ingestion is disabled in this deployment")


router = APIRouter(prefix="/ingestion", tags=["Universal Ingestion"],
                   dependencies=[Depends(private_development_only)])
FORMATS = {"txt": "text/plain", "epub": "application/epub+zip",
           "pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
MAX_UPLOAD = int(os.getenv("D1_MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))
TEMP_ROOT = Path(__file__).resolve().parents[2] / "data" / "ingestion_tmp"


class JobOut(BaseModel):
    id: str
    book_id: str
    status: str
    stage: str
    source_format: str
    expected_sections: int
    processed_sections: int
    expected_chunks: int
    indexed_chunks: int
    extracted_characters: int
    warnings: list[str]
    error_code: str | None


class ReviewDecision(BaseModel):
    reason: str = Field(min_length=10, max_length=500)


class PageCorrection(BaseModel):
    action: Literal["transcribe", "confirm_nontext"] = "transcribe"
    text: str = Field(default="", max_length=20000)
    role: Literal["illustration", "blank", "back_matter"] | None = None
    reason: str = Field(min_length=10, max_length=500)


class SourceUnitOut(BaseModel):
    id: str
    ordinal: int
    source_start: int
    source_end: int
    locator: dict | None


class SourceOut(BaseModel):
    book_id: str
    chapter_id: str
    chapter_ordinal: int
    offset: int
    total_characters: int
    text: str
    units: list[SourceUnitOut]


class SourcePassageOut(BaseModel):
    book_id: str
    chapter_id: str
    unit_id: str
    ordinal: int
    text: str
    locator: dict | None
    canonical_version: str | None = None


class ExactSourceOut(BaseModel):
    book_id: str
    chapter_id: str
    canonical_version: str
    source_start: int
    source_end: int
    text: str
    locator: dict | None
    location_precision: str


@router.get("/books/{book_id}/source-span", response_model=ExactSourceOut)
def exact_source_span(book_id: str, canonical_version: str = Query(min_length=64, max_length=64),
                      start: int = Query(ge=0), end: int = Query(gt=0),
                      db: Session = Depends(get_db)):
    from app.services.citation_provenance import locator_from_blocks
    book = owned_book(db, book_id)
    if end <= start or end - start > 3000:
        raise HTTPException(422, "Source passage range is invalid")
    version = db.scalar(select(SourceVersion).where(SourceVersion.book_id == book_id,
        SourceVersion.canonical_version == canonical_version,
        SourceVersion.owner_id == book.owner_id))
    if not version or version.status not in {"active", "historical"}:
        raise HTTPException(404, "Source version not found")
    chunk = db.scalar(select(RetrievalChunk).where(RetrievalChunk.book_id == book_id,
        RetrievalChunk.canonical_version == canonical_version,
        RetrievalChunk.source_start == start, RetrievalChunk.source_end == end))
    if not chunk:
        raise HTTPException(404, "Indexed source passage not found")
    blocks = db.scalars(select(DocumentBlock).where(DocumentBlock.book_id == book_id,
        DocumentBlock.canonical_version == canonical_version,
        DocumentBlock.source_start < end, DocumentBlock.source_end > start)
        .order_by(DocumentBlock.ordinal)).all()
    if not blocks:
        raise HTTPException(409, "Source passage provenance is missing")
    first, last = blocks[0], blocks[-1]
    raw = download_range(version.normalized_storage_key, first.source_byte_start, last.source_byte_end)
    decoded = raw.decode("utf-8")
    passage = decoded[start - first.source_start:end - first.source_start]
    if hashlib.sha256(passage.encode("utf-8")).hexdigest() != chunk.source_hash:
        raise HTTPException(409, "Stored source passage changed")
    locator = locator_from_blocks(blocks, start, end,
        json.loads(chunk.locator_json).get("source"))
    return {"book_id": book_id, "chapter_id": chunk.chapter_id,
            "canonical_version": canonical_version, "source_start": start,
            "source_end": end, "text": passage, "locator": locator,
            "location_precision": "source_span"}


class SourceVersionOut(BaseModel):
    id: str
    canonical_version: str
    status: str
    structure_version: str
    chapter_count: int
    unit_count: int
    chunk_count: int
    warnings: list[str]
    comparison: dict


class ReprocessOut(BaseModel):
    id: str
    book_id: str
    status: str
    stage: str
    version_id: str | None
    error_code: str | None


class ActivateSource(BaseModel):
    expected_active_version: str = Field(min_length=64, max_length=64)


def _version_out(version: SourceVersion) -> dict:
    return {"id": version.id, "canonical_version": version.canonical_version,
            "status": version.status, "structure_version": version.structure_version,
            "chapter_count": version.chapter_count, "unit_count": version.unit_count,
            "chunk_count": version.chunk_count, "warnings": json.loads(version.warnings_json),
            "comparison": json.loads(version.comparison_json)}


def _reprocess_out(job: SourceReprocessJob) -> dict:
    return {name: getattr(job, name) for name in
            ("id", "book_id", "status", "stage", "version_id", "error_code")}


@router.post("/books/{book_id}/reprocess", status_code=202, response_model=ReprocessOut)
def reprocess_source(book_id: str, db: Session = Depends(get_db)):
    book = owned_book(db, book_id)
    if (book.status != "ready" and book.extraction_status != "needs_review") or (
            book.source_format != "pdf" or not book.original_sha256 or not book.normalized_storage_key):
        raise HTTPException(409, "A checkpointed PDF with its private original is required")
    existing = db.scalar(select(SourceReprocessJob).where(
        SourceReprocessJob.book_id == book_id,
        SourceReprocessJob.status.in_(("queued", "running"))).limit(1))
    if existing:
        return _reprocess_out(existing)
    job = SourceReprocessJob(id=str(uuid.uuid4()), book_id=book_id,
        owner_id=book.owner_id, original_sha256=book.original_sha256,
        status="queued", stage="prepare", attempts=0)
    db.add(job)
    db.commit()
    return _reprocess_out(job)


@router.get("/books/{book_id}/reprocess/{job_id}", response_model=ReprocessOut)
def reprocess_status(book_id: str, job_id: str, db: Session = Depends(get_db)):
    owned_book(db, book_id)
    job = db.get(SourceReprocessJob, job_id)
    if not job or job.book_id != book_id:
        raise HTTPException(404, "Reprocessing job not found")
    return _reprocess_out(job)


@router.post("/books/{book_id}/reprocess/{job_id}/retry", response_model=ReprocessOut)
def retry_reprocessing(book_id: str, job_id: str, db: Session = Depends(get_db)):
    book = owned_book(db, book_id)
    job = db.scalar(select(SourceReprocessJob).where(SourceReprocessJob.id == job_id,
        SourceReprocessJob.book_id == book_id, SourceReprocessJob.owner_id == book.owner_id)
        .with_for_update())
    if not job or job.status != "failed":
        raise HTTPException(409, "Reprocessing job is not retryable")
    if job.error_code in {"source_mismatch", "needs_review", "unsupported_format", "incomplete_document"}:
        raise HTTPException(409, "Resolve the source issue before retrying")
    job.attempts = 0
    job.error_code = None
    job.status = "queued"
    db.commit()
    return _reprocess_out(job)


@router.post("/books/{book_id}/reprocess/{job_id}/cancel", response_model=ReprocessOut)
def cancel_reprocessing(book_id: str, job_id: str, db: Session = Depends(get_db)):
    book = owned_book(db, book_id)
    job = db.scalar(select(SourceReprocessJob).where(SourceReprocessJob.id == job_id,
        SourceReprocessJob.book_id == book_id, SourceReprocessJob.owner_id == book.owner_id)
        .with_for_update())
    if not job or job.status not in {"queued", "running", "needs_review"}:
        raise HTTPException(409, "Reprocessing job cannot be canceled")
    job.cancel_requested = 1
    if job.status != "running":
        job.status = "canceled"
    db.commit()
    return _reprocess_out(job)


@router.get("/books/{book_id}/source-versions", response_model=list[SourceVersionOut])
def source_versions(book_id: str, db: Session = Depends(get_db)):
    owned_book(db, book_id)
    rows = db.scalars(select(SourceVersion).where(SourceVersion.book_id == book_id)
        .order_by(SourceVersion.created_at, SourceVersion.id)).all()
    return [_version_out(row) for row in rows]


@router.post("/books/{book_id}/source-versions/{version_id}/accept-review", response_model=SourceVersionOut)
def accept_source_review(book_id: str, version_id: str, body: ReviewDecision,
                         db: Session = Depends(get_db)):
    book = owned_book(db, book_id)
    version = db.scalar(select(SourceVersion).where(SourceVersion.id == version_id,
        SourceVersion.book_id == book_id, SourceVersion.owner_id == book.owner_id)
        .with_for_update())
    if not version or version.status != "needs_review":
        raise HTTPException(404, "Reviewable source version not found")
    if version.original_sha256 != book.original_sha256:
        raise HTTPException(409, "Original source identity changed")
    job = db.scalar(select(SourceReprocessJob).where(
        SourceReprocessJob.version_id == version_id).order_by(SourceReprocessJob.created_at.desc())
        .with_for_update().limit(1))
    if not job or job.status != "needs_review":
        raise HTTPException(409, "Source is not awaiting review")
    warnings = json.loads(version.warnings_json)
    if any(classify_warning(warning)["blocks_publication"] for warning in warnings):
        raise HTTPException(409, "Candidate has unresolved source integrity issues")
    if version.chapter_count < 1 or version.chunk_count < 1:
        raise HTTPException(409, "Candidate source structure is incomplete")
    comparison = json.loads(version.comparison_json)
    comparison["review_reason"] = body.reason[:200]
    version.comparison_json = json.dumps(comparison)
    version.status = "prepared"
    job.stage, job.status = "index", "queued"
    job.attempts = 0
    db.commit()
    return _version_out(version)


@router.post("/books/{book_id}/source-versions/{version_id}/activate", response_model=SourceVersionOut)
def activate_source_version(book_id: str, version_id: str, body: ActivateSource,
                            db: Session = Depends(get_db)):
    from app.services.ingestion_index import verify_ids
    from app.services.source_reprocessing import activate
    book = owned_book(db, book_id)
    version = db.scalar(select(SourceVersion).where(SourceVersion.id == version_id,
        SourceVersion.book_id == book_id, SourceVersion.owner_id == book.owner_id))
    if not version or version.status != "ready":
        raise HTTPException(404, "Ready source candidate not found")
    ids = db.scalars(select(RetrievalChunk.id).where(RetrievalChunk.book_id == book_id,
        RetrievalChunk.canonical_version == version.canonical_version)
        .order_by(RetrievalChunk.ordinal)).all()
    if len(ids) != version.chunk_count:
        raise HTTPException(409, "Candidate index is incomplete")
    owner = book.owner_id
    db.rollback()  # Qdrant verification must not hold a PostgreSQL lock.
    try:
        for start in range(0, len(ids), 64):
            verify_ids(ids[start:start + 64])
    except Exception as exc:
        raise HTTPException(409, "Candidate index could not be verified") from exc
    return _version_out(activate(db, book_id, version_id, owner,
                                 body.expected_active_version))


def _out(job: IngestionJob) -> dict:
    return {"id": job.id, "book_id": job.book_id, "status": job.status, "stage": job.stage,
            "source_format": job.source_format, "expected_sections": job.expected_sections,
            "processed_sections": job.processed_sections, "expected_chunks": job.expected_chunks,
            "indexed_chunks": job.indexed_chunks, "extracted_characters": job.extracted_characters,
            "warnings": json.loads(job.warnings_json), "error_code": job.error_code}


@router.get("/jobs/{job_id}/review")
def review_summary(job_id: str, db: Session = Depends(get_db)):
    job = _job(db, job_id)
    run = db.scalar(select(ExtractionRun).where(ExtractionRun.job_id == job.id)
                    .order_by(ExtractionRun.created_at.desc()).limit(1))
    pages = db.scalars(select(ExtractionPage).where(ExtractionPage.run_id == run.id)
                       .order_by(ExtractionPage.page_number)).all() if run else []
    decisions = db.scalars(select(ExtractionReviewDecision).join(ExtractionRun).where(
        ExtractionRun.book_id == job.book_id,
        ExtractionRun.source_sha256 == job.original_sha256,
        ExtractionReviewDecision.owner_id == db.info.get("owner_id"))
        .order_by(ExtractionReviewDecision.created_at,
                  ExtractionReviewDecision.id)).all() if run else []
    decisions_by_page = {decision.page_number: decision for decision in decisions}
    warnings = json.loads(job.warnings_json)
    coverage = bool(run and len(pages) == run.expected_pages and
                    all(page.page_number == index for index, page in enumerate(pages, 1)))
    unresolved = [page.page_number for page in pages if page.method == "uncertain" or page.needs_review]
    # Preserve the legacy accept-review contract, but make its actual eligibility
    # visible to clients before they offer a continuation action.
    integrity_warning = any(classify_warning(warning)["blocks_publication"]
                            for warning in warnings)
    eligible = bool(job.status == "needs_review" and job.source_format == "pdf"
                    and coverage and not unresolved and not integrity_warning)
    return {"job_id": job.id, "quality_state": "integrity_blocked" if unresolved or not coverage or integrity_warning
            else "needs_review" if job.status == "needs_review" else "ready_with_warnings",
            "review_eligible": eligible, "coverage_verified": coverage,
            "warning_groups": summarize_warnings(warnings),
            "pages": [{"page": page.page_number, "method": page.method,
                       "confidence": page.confidence, "needs_review": bool(page.needs_review),
                       "correction_recorded": bool(decisions_by_page.get(page.page_number) and
                           decisions_by_page[page.page_number].artifact_sha256 == page.artifact_sha256)}
                      for page in pages if page.needs_review or page.method == "uncertain"]}


@router.get("/jobs/{job_id}/pages/{page_number}")
def review_page(job_id: str, page_number: int, db: Session = Depends(get_db)):
    job = _job(db, job_id)
    run = db.scalar(select(ExtractionRun).where(ExtractionRun.job_id == job.id)
                    .order_by(ExtractionRun.created_at.desc()).limit(1))
    page = db.scalar(select(ExtractionPage).where(ExtractionPage.run_id == run.id,
                     ExtractionPage.page_number == page_number)) if run else None
    if not page:
        raise HTTPException(404, "Page checkpoint not found")
    raw = download_limited(page.artifact_key, 2 * 1024 * 1024)
    if hashlib.sha256(raw).hexdigest() != page.artifact_sha256:
        raise HTTPException(409, "Page checkpoint identity changed")
    artifact = json.loads(raw)
    return {"page": page_number, "method": page.method, "confidence": page.confidence,
            "page_role": artifact.get("page_role", "unknown"),
            "warnings": artifact.get("warnings", []), "blocks": artifact.get("blocks", []),
            "candidates": artifact.get("candidates", []), "layout": artifact.get("layout"),
            "nontext_eligible": _nontext_eligible(page, artifact, run.expected_pages),
            "needs_review": bool(page.needs_review)}


def _nontext_eligible(page: ExtractionPage, artifact: dict, total_pages: int) -> bool:
    """Allow a human nontext decision only with no substantial readable candidate."""
    if page.method == "ocr" and page.page_number == total_pages:
        text = " ".join(block.get("text", "") for block in artifact.get("blocks", []))
        return len(text.strip()) <= 5 and (page.confidence or 0) < 40
    if page.method != "uncertain":
        return False
    candidates = artifact.get("candidates") or artifact.get("blocks", [])
    from app.services.document_quality import assess_text
    return all(len(item.get("text", "")) < 80 and
               assess_text(item.get("text", "")).score < 0.65
               for item in candidates)


@router.post("/jobs/{job_id}/pages/{page_number}/corrections", status_code=201)
def correct_review_page(job_id: str, page_number: int, body: PageCorrection,
                        db: Session = Depends(get_db)):
    job = _job(db, job_id)
    book = owned_book(db, job.book_id)
    if job.source_format != "pdf" or job.status != "needs_review":
        raise HTTPException(409, "Page correction is unavailable")
    run = db.scalar(select(ExtractionRun).where(ExtractionRun.job_id == job.id)
                    .order_by(ExtractionRun.created_at.desc()).limit(1))
    page = db.scalar(select(ExtractionPage).where(ExtractionPage.run_id == run.id,
                     ExtractionPage.page_number == page_number)) if run else None
    if not page or not (page.needs_review or page.method == "uncertain"):
        raise HTTPException(409, "This page does not require a correction")
    if db.scalar(select(SourceReprocessJob.id).where(SourceReprocessJob.book_id == book.id,
            SourceReprocessJob.status.in_(("queued", "running"))).limit(1)):
        raise HTTPException(409, "Wait for the current source candidate to finish")
    source_artifact = download_limited(page.artifact_key, 2 * 1024 * 1024)
    if hashlib.sha256(source_artifact).hexdigest() != page.artifact_sha256:
        raise HTTPException(409, "Page checkpoint identity changed")
    content = body.text.strip()
    if body.action == "confirm_nontext":
        role_matches_page = (body.role == "back_matter" if page_number == run.expected_pages
                             else body.role in {"illustration", "blank"})
        if not role_matches_page or content or not _nontext_eligible(page, json.loads(source_artifact), run.expected_pages):
            raise HTTPException(409, "This page cannot be confirmed as nontext")
    elif not content or len(content.encode("utf-8")) > 2 * 1024 * 1024:
        raise HTTPException(422, "Correction text is empty or too large")
    import io
    raw = json.dumps({"action": body.action, "role": body.role,
                      "text": content, "page": page_number,
                      "original_artifact_sha256": page.artifact_sha256}, ensure_ascii=False).encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    decision_id = str(uuid.uuid4())
    key = f"users/{book.owner_id}/books/{book.id}/review/{run.id}/{decision_id}-{digest}.json"
    upload_stream(io.BytesIO(raw), key, "application/json", digest)
    if object_sha256(key) != digest:
        raise HTTPException(502, "Correction artifact could not be verified")
    db.add(ExtractionReviewDecision(id=decision_id, run_id=run.id, owner_id=book.owner_id,
        page_number=page_number, artifact_sha256=page.artifact_sha256,
        corrected_key=key, corrected_sha256=digest, reason=body.reason))
    db.commit()
    return {"id": decision_id, "page": page_number, "status": "recorded",
            "requires_new_candidate": True}


@router.get("/jobs/{job_id}/pages/{page_number}/scan")
def review_scan(job_id: str, page_number: int, db: Session = Depends(get_db)):
    job = _job(db, job_id)
    book = owned_book(db, job.book_id)
    if job.source_format != "pdf" or not 1 <= page_number <= job.expected_sections:
        raise HTTPException(404, "PDF page not found")
    raw = download_limited(book.storage_key, MAX_UPLOAD)
    if hashlib.sha256(raw).hexdigest() != book.original_sha256:
        raise HTTPException(409, "Original PDF identity changed")
    import io
    import pypdfium2 as pdfium
    document = pdfium.PdfDocument(raw)
    try:
        if page_number > len(document):
            raise HTTPException(404, "PDF page not found")
        page = document[page_number - 1]
        try:
            width, height = page.get_size()
            if width * height * 1.5 ** 2 > 14_000_000 or max(width, height) * 1.5 > 6000:
                raise HTTPException(413, "PDF page dimensions exceed review preview budget")
            image = page.render(scale=1.5).to_pil()
            try:
                output = io.BytesIO()
                image.save(output, format="PNG")
            finally:
                image.close()
        finally:
            page.close()
    finally:
        document.close()
    return Response(content=output.getvalue(), media_type="image/png",
                    headers={"Cache-Control": "private, no-store"})


def _job(db: Session, job_id: str) -> IngestionJob:
    job = db.get(IngestionJob, job_id)
    if not job:
        raise HTTPException(404, "Ingestion job not found")
    owned_book(db, job.book_id)
    return job


@router.post("/upload", status_code=202, response_model=JobOut)
def upload(file: UploadFile = File(...), idempotency_key: str | None = Header(default=None, max_length=120),
           db: Session = Depends(get_db)):
    filename = file.filename or ""
    if (not filename or len(filename) > 255 or Path(filename.replace("\\", "/")).name != filename
            or any(ord(c) < 32 for c in filename)):
        raise HTTPException(400, "Invalid filename")
    extension = Path(filename).suffix.lower().lstrip(".")
    if extension not in FORMATS:
        raise HTTPException(400, "Supported formats: TXT, EPUB, PDF, DOCX")
    TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="folioryn-upload-", dir=TEMP_ROOT) as directory:
        path = Path(directory) / "source"
        digest = hashlib.sha256()
        size = 0
        try:
            with path.open("wb") as stream:
                while chunk := file.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise HTTPException(413, "File exceeds configured upload limit")
                    digest.update(chunk)
                    stream.write(chunk)
            if not size:
                raise HTTPException(400, "File is empty")
            try:
                source_format = sniff(path, filename)
            except ExtractionError as exc:
                raise HTTPException(400, exc.code) from exc
            original_hash = digest.hexdigest()
            owner = owner_id(db)
            max_books = int(os.getenv("DEMO_MAX_BOOKS_PER_USER", "0") or "0")
            if max_books > 0:
                book_count = db.scalar(select(func.count(Book.id)).where(Book.owner_id == owner)) or 0
                if book_count >= max_books:
                    raise HTTPException(429, f"Tài khoản demo giới hạn tối đa {max_books} cuốn sách.")
            max_active = int(os.getenv("DEMO_MAX_ACTIVE_JOBS_PER_USER", "0") or "0")
            if max_active > 0:
                active_count = db.scalar(select(func.count(IngestionJob.id)).where(
                    IngestionJob.owner_id == owner,
                    IngestionJob.status.in_(("queued", "running")),
                )) or 0
                if active_count >= max_active:
                    raise HTTPException(429, "Bạn đang có sách khác đang xử lý. Vui lòng chờ hoàn tất.")
            key = hashlib.sha256(f"{owner}:{idempotency_key}".encode()).hexdigest() if idempotency_key else str(uuid.uuid4())
            existing = db.scalar(select(IngestionJob).where(IngestionJob.request_key == key))
            if existing:
                if existing.original_sha256 != original_hash or existing.source_format != source_format:
                    raise HTTPException(409, "Idempotency key belongs to another file")
                if existing.stage != "upload" or existing.status != "failed":
                    return _out(existing)
                job = existing
                book = db.get(Book, job.book_id)
                book_id, storage_key = book.id, book.storage_key
                job.status = "receiving"
                job.error_code = None
                book.status = "processing"
            else:
                book_id = str(uuid.uuid4())
                storage_key = (f"users/{owner}/books/{book_id}/original.{source_format}" if owner else
                               f"books/{book_id}/original.{source_format}")
                book = Book(id=book_id, owner_id=owner, filename=filename, title=Path(filename).stem,
                            storage_key=storage_key, size_bytes=size, status="processing",
                            source_format=source_format, original_sha256=original_hash,
                            extraction_status="pending")
                job = IngestionJob(id=str(uuid.uuid4()), book_id=book_id, request_key=key,
                    source_format=source_format, original_sha256=original_hash,
                    canonical_version=hashlib.sha256((original_hash + ":d1-nfc-v1").encode()).hexdigest(),
                    status="receiving", stage="upload", desired_state="run", lease_generation=0,
                    attempts=0, max_attempts=3, expected_sections=0, processed_sections=0,
                    expected_chunks=0, indexed_chunks=0, extracted_characters=0,
                    warning_count=0, warnings_json="[]")
                db.add(book)
                db.add(job)
            try:
                db.commit()
            except IntegrityError as exc:
                db.rollback()
                raise HTTPException(409, "Upload request conflicts with an existing job") from exc
            try:
                with path.open("rb") as stream:
                    upload_stream(stream, storage_key, FORMATS[source_format], original_hash)
                if object_sha256(storage_key) != original_hash:
                    raise HTTPException(502, "Uploaded source could not be verified")
                job.stage = "parse"
                job.status = "queued"
                db.commit()
            except Exception as exc:
                db.rollback()
                persisted = db.get(IngestionJob, job.id)
                if persisted and persisted.status == "receiving":
                    persisted.status = "failed"
                    persisted.error_code = "upload_unavailable"
                    db.get(Book, book_id).status = "failed"
                    try:
                        db.commit()
                    except Exception:
                        db.rollback()
                raise HTTPException(502, f"Source upload was not confirmed; job {job.id} requires reconciliation") from exc
            return _out(job)
        finally:
            file.file.close()


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str, db: Session = Depends(get_db)):
    return _out(_job(db, job_id))


@router.get("/jobs", response_model=list[JobOut])
def list_jobs(book_id: str, limit: int = Query(default=20, ge=1, le=100),
              db: Session = Depends(get_db)):
    owned_book(db, book_id)
    jobs = db.scalars(select(IngestionJob).where(IngestionJob.book_id == book_id)
                      .order_by(IngestionJob.created_at.desc()).limit(limit)).all()
    return [_out(job) for job in jobs]


@router.post("/jobs/{job_id}/retry", response_model=JobOut)
def retry(job_id: str, db: Session = Depends(get_db)):
    job = _job(db, job_id)
    if job.status == "ocr_required":
        try:
            retry_ocr_required(db, job, owner_id(db))
        except ValueError as exc:
            raise HTTPException(409, "OCR retry is unavailable for this book") from exc
        return _out(job)
    if job.status not in {"failed", "waiting_retry", "ocr_required"} or job.attempts >= job.max_attempts or job.stage == "upload":
        raise HTTPException(409, "Job cannot be retried")
    job.status = "queued"
    job.error_code = None
    job.next_attempt_at = None
    db.get(Book, job.book_id).status = "processing"
    db.commit()
    return _out(job)


@router.post("/jobs/{job_id}/cancel", response_model=JobOut)
def cancel(job_id: str, db: Session = Depends(get_db)):
    job = _job(db, job_id)
    if job.status in {"ready", "canceled"}:
        raise HTTPException(409, "Job cannot be canceled")
    job.desired_state = "cancel"
    if job.status != "running":
        job.status = "canceled"
        db.get(Book, job.book_id).status = "canceled"
    db.commit()
    return _out(job)


@router.post("/jobs/{job_id}/accept-review", response_model=JobOut)
def accept_review(job_id: str, body: ReviewDecision, db: Session = Depends(get_db)):
    job = _job(db, job_id)
    if job.status != "needs_review":
        raise HTTPException(409, "Job is not awaiting extraction review")
    if job.source_format == "pdf":
        run = db.scalar(select(ExtractionRun).where(ExtractionRun.job_id == job.id)
                        .order_by(ExtractionRun.created_at.desc()).limit(1))
        if not run:
            raise HTTPException(409, "PDF page evidence is unavailable")
        pages = db.scalars(select(ExtractionPage).where(ExtractionPage.run_id == run.id)).all()
        if len(pages) != run.expected_pages or any(page.page_number != number for number, page in
                enumerate(sorted(pages, key=lambda item: item.page_number), 1)) or any(
                page.method == "uncertain" or page.needs_review for page in pages):
            raise HTTPException(409, "PDF has missing or uncertain page content; review cannot override extraction integrity")
    warnings = json.loads(job.warnings_json)
    if any(classify_warning(warning)["blocks_publication"] for warning in warnings):
        raise HTTPException(409, "PDF has unresolved source integrity issues")
    warnings.append("human_review_accepted:" + body.reason[:200])
    job.warnings_json = json.dumps(warnings)
    job.status = "queued"
    job.stage = "index"
    db.get(Book, job.book_id).extraction_status = "reviewed"
    db.commit()
    return _out(job)


@router.get("/books/{book_id}/chapters/{chapter_id}/source", response_model=SourceOut)
def source(book_id: str, chapter_id: str, offset: int = Query(default=0, ge=0),
           limit: int = Query(default=5000, ge=1, le=5000), db: Session = Depends(get_db)):
    book = owned_book(db, book_id)
    chapter = db.get(Chapter, chapter_id)
    if not book or not chapter or chapter.book_id != book_id:
        raise HTTPException(404, "Chapter not found")
    if chapter.canonical_version != book.canonical_version:
        raise HTTPException(404, "Chapter is not in the active source")
    if book.status != "ready":
        raise HTTPException(409, "Book is not ready")
    text = chapter_text(book, chapter)
    units = db.scalars(select(SourceUnit).where(SourceUnit.chapter_id == chapter_id)
                       .order_by(SourceUnit.ordinal)).all()
    from app.services.citation_provenance import locator_from_blocks
    blocks = db.scalars(select(DocumentBlock).where(DocumentBlock.book_id == book_id,
        DocumentBlock.canonical_version == chapter.canonical_version,
        DocumentBlock.source_start < chapter.source_end,
        DocumentBlock.source_end > chapter.source_start).order_by(DocumentBlock.ordinal)).all()
    return {"book_id": book_id, "chapter_id": chapter_id, "chapter_ordinal": chapter.ordinal,
            "offset": offset, "total_characters": len(text), "text": text[offset:offset + limit],
            "units": [{"id": u.id, "ordinal": u.ordinal,
                       "source_start": u.source_start, "source_end": u.source_end,
                       "locator": locator_from_blocks(blocks, u.source_start, u.source_end,
                           json.loads(u.source_locator) if u.source_locator else None)}
                      for u in units if u.source_start < chapter.source_start + offset + limit and
                      u.source_end > chapter.source_start + offset]}


@router.get("/books/{book_id}/units/{unit_id}/source", response_model=SourcePassageOut)
def source_passage(book_id: str, unit_id: str, db: Session = Depends(get_db)):
    book = owned_book(db, book_id)
    if book.status != "ready":
        raise HTTPException(409, "Book is not ready")
    unit = db.get(SourceUnit, unit_id)
    chapter = db.get(Chapter, unit.chapter_id) if unit else None
    if chapter is None or chapter.book_id != book_id:
        raise HTTPException(404, "Source passage not found")
    # Historical unit IDs remain resolvable to their immutable source, but
    # the response must explicitly identify which version produced them.
    from app.services.citation_provenance import locator_for_span
    locator = locator_for_span(db, book_id, unit.canonical_version,
        unit.source_start, unit.source_end,
        json.loads(unit.source_locator) if unit.source_locator else None)
    return {"book_id": book_id, "chapter_id": chapter.id, "unit_id": unit.id,
            "ordinal": unit.ordinal, "text": unit_text(book, chapter, unit),
            "locator": locator, "canonical_version": unit.canonical_version}
