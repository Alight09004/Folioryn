
import uuid
import logging
from pathlib import Path

from fastapi import (
    APIRouter,
    UploadFile,
    File,
    HTTPException,
    Depends,
    Query,
    Response,
)
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.book import Book
from app.models.translation import TranslationJob
from app.core.auth import owner_id, owned_book
from app.services.storage import upload_file, download_file, delete_file
from app.services.retrieval import index_book, delete_book_vectors
from app.services.book_processing import commit_changes, mark_book_failed, delete_book_records


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/storage",
    tags=["Storage & Book Management"],
)


# Upload configuration
MAX_FILE_SIZE = 5 * 1024 * 1024

ALLOWED_TYPES = {
    ".txt": "text/plain; charset=utf-8",
}


def _translation_progress_map(db: Session, book_ids: list[str]) -> dict[str, tuple[int | None, str | None]]:
    if not book_ids:
        return {}
    from app.services.translation_jobs import job_progress
    jobs = db.scalars(
        select(TranslationJob)
        .where(TranslationJob.book_id.in_(book_ids))
        .order_by(TranslationJob.created_at.desc())
    ).all()
    out: dict[str, tuple[int | None, str | None]] = {}
    for job in jobs:
        if job.book_id in out:
            continue
        prog = job_progress(db, job)
        total = prog.get("total_units") or 0
        done = prog.get("completed_units") or 0
        if total > 0:
            pct = min(100, max(0, round(done * 100 / total)))
        else:
            pct = 100 if job.status == "completed" else 0
        effective_status = job.status
        if total > 0 and done >= total and job.status == "failed":
            effective_status = "completed"
        out[job.book_id] = (pct, effective_status)
    return out


def _book_out(
    book: Book,
    owner: str | None,
    translation_info: tuple[int | None, str | None] | None = None,
) -> dict:
    value = book.to_dict()
    if owner is not None:
        value.pop("storage_key", None)
        value.pop("normalized_storage_key", None)
    cover_key = value.pop("cover_storage_key", None)
    if cover_key:
        version = int(book.updated_at.timestamp()) if book.updated_at else 1
        value["cover_url"] = f"/backend/storage/books/{book.id}/cover?v={version}"
    else:
        value["cover_url"] = None
    if translation_info is not None:
        value["translation_progress"], value["translation_status"] = translation_info
    else:
        value.setdefault("translation_progress", None)
        value.setdefault("translation_status", None)
    return value


COVER_MAX_BYTES = 5 * 1024 * 1024


def _detect_image_type(data: bytes) -> tuple[str, str] | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("png", "image/png")
    if data.startswith(b"\xff\xd8\xff"):
        return ("jpg", "image/jpeg")
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ("webp", "image/webp")
    return None


# Upload and index a book
@router.post("/upload", status_code=201)
def upload_book_to_storage(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    try:
        filename = Path(
            (file.filename or "").replace("\\", "/")
        ).name

        if not filename or filename in (".", "..") or any(ord(c) < 32 for c in filename):
            raise HTTPException(status_code=400, detail="Invalid filename")

        suffix = Path(filename).suffix.lower()

        # Validate file extension
        if suffix not in ALLOWED_TYPES:
            raise HTTPException(
                status_code=400,
                detail="Only TXT files are supported",
            )

        if len(filename) > 255:
            raise HTTPException(
                status_code=400,
                detail="Filename is too long",
            )

        # Read with a size limit
        raw_bytes = file.file.read(MAX_FILE_SIZE + 1)

        if len(raw_bytes) > MAX_FILE_SIZE:
            raise HTTPException(
                status_code=413,
                detail="File exceeds 5 MB limit",
            )

        if not raw_bytes:
            raise HTTPException(
                status_code=400,
                detail="File is empty",
            )

        # Validate text encoding
        try:
            text = raw_bytes.decode("utf-8-sig")

        except UnicodeDecodeError as exc:
            raise HTTPException(
                status_code=400,
                detail="TXT files must use UTF-8 encoding",
            ) from exc

        if not text.strip():
            raise HTTPException(
                status_code=400,
                detail="File content is empty",
            )

        # Generate a canonical book ID
        book_id = str(uuid.uuid4())
        owner = owner_id(db)

        storage_key = (
            f"users/{owner}/books/{book_id}/original{suffix}" if owner else
            f"books/{book_id}/original{suffix}"
        )

        # Step 1: Create metadata in Neon
        book = Book(
            id=book_id,
            owner_id=owner,
            filename=filename,
            title=Path(filename).stem,
            storage_key=storage_key,
            size_bytes=len(raw_bytes),
            character_count=len(text),
            chunk_count=0,
            chapter_count=0,
            status="processing",
        )

        db.add(book)
        commit_changes(db)

        # Step 2: Upload original file to R2
        try:
            upload_file(
                file_bytes=raw_bytes,
                key=storage_key,
                content_type=ALLOWED_TYPES[suffix],
            )

        except HTTPException:
            mark_book_failed(db, book_id)
            raise

        except Exception as exc:
            mark_book_failed(db, book_id)

            logger.error(
                "R2 upload failed for book %s: %s",
                book_id,
                type(exc).__name__,
            )

            raise HTTPException(
                status_code=502,
                detail="Failed to upload book",
            ) from exc

        # Step 3: Update processing status
        book.status = "indexing"
        try:
            commit_changes(db)
        except HTTPException:
            mark_book_failed(db, book_id)
            raise

        # Step 4: Index book into Qdrant
        try:
            indexing_info = index_book(
                book_id=book_id,
                filename=filename,
                text=text,
                **({"owner_id": owner} if owner else {}),
            )

            # Verify consistent book identity
            if indexing_info["book_id"] != book_id:
                raise RuntimeError(
                    "Book ID mismatch during indexing"
                )

            chunk_count = indexing_info["chunks_indexed"]
            chapter_count = indexing_info["chapters"]

            if (
                not isinstance(chunk_count, int)
                or chunk_count <= 0
                or not isinstance(chapter_count, int)
                or chapter_count < 0
            ):
                raise RuntimeError(
                    "Invalid indexing result"
                )

        except Exception as exc:
            mark_book_failed(db, book_id)

            logger.error(
                "Indexing failed for book %s: %s",
                book_id,
                type(exc).__name__,
            )

            raise HTTPException(
                status_code=502,
                detail="Failed to index book",
            ) from exc

        # Step 5: Save final indexing metadata
        book.chunk_count = chunk_count
        book.chapter_count = chapter_count
        book.status = "ready"

        try:
            commit_changes(db)
        except HTTPException:
            # The commit outcome may be uncertain. Keep the R2 object and
            # vectors for reconciliation; try to make the record non-ready.
            mark_book_failed(db, book_id)
            raise

        # Preserve existing API response structure
        return {
            "book": _book_out(book, owner),
            "indexing": indexing_info,
            "message": (
                "Book uploaded to R2 and "
                "indexed successfully"
            ),
        }

    finally:
        file.file.close()


# List books with pagination
@router.get("/books")
def list_books(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    owner = owner_id(db)
    statement = (
        select(Book)
        .where(Book.owner_id == owner)
        .order_by(
            Book.created_at.desc(),
            Book.id.desc(),
        )
        .offset(offset)
        .limit(limit)
    )

    books = db.scalars(statement).all()
    progress_map = _translation_progress_map(db, [b.id for b in books])

    return [_book_out(book, owner, progress_map.get(book.id)) for book in books]


# Retrieve book metadata
@router.get("/books/{book_id}")
def get_book_details(
    book_id: str,
    db: Session = Depends(get_db),
):
    book = owned_book(db, book_id)
    progress_map = _translation_progress_map(db, [book.id])
    return _book_out(book, owner_id(db), progress_map.get(book.id))


class BookUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    author: str | None = Field(default=None, max_length=255)
    source_language: str | None = Field(default=None, max_length=24)


@router.patch("/books/{book_id}")
def update_book_details(
    book_id: str,
    body: BookUpdate,
    db: Session = Depends(get_db),
):
    book = owned_book(db, book_id)
    fields = body.model_fields_set
    if "title" in fields:
        cleaned_title = (body.title or "").strip()
        if not cleaned_title:
            raise HTTPException(status_code=422, detail="Book title cannot be empty")
        book.title = cleaned_title
    if "author" in fields:
        cleaned_author = (body.author or "").strip()
        book.author = cleaned_author or None
    if "source_language" in fields:
        from app.services.source_language import SUPPORTED_SOURCE_CODES, normalize_language_code
        norm_lang = normalize_language_code(body.source_language)
        if norm_lang not in (SUPPORTED_SOURCE_CODES | {"und", "mul"}):
            raise HTTPException(status_code=422, detail="Unsupported source language code")
        book.source_language = norm_lang
    commit_changes(db)
    db.refresh(book)
    return _book_out(book, owner_id(db))


@router.delete("/books/{book_id}", status_code=204)
def delete_book(
    book_id: str,
    db: Session = Depends(get_db),
):
    book = owned_book(db, book_id)
    owner = owner_id(db)
    storage_keys = delete_book_records(db, book)

    for key in storage_keys:
        try:
            delete_file(key)
        except Exception as exc:
            logger.warning("Storage cleanup failed for book %s (%s): %s", book_id, key, type(exc).__name__)

    try:
        delete_book_vectors(book_id=book_id, owner_id=owner)
    except Exception as exc:
        logger.warning("Vector cleanup failed for book %s: %s", book_id, type(exc).__name__)

    return Response(status_code=204)


@router.post("/books/{book_id}/cover")
def upload_book_cover(
    book_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    book = owned_book(db, book_id)
    data = file.file.read(COVER_MAX_BYTES + 1)
    if not data:
        raise HTTPException(status_code=400, detail="Ảnh bìa trống.")
    if len(data) > COVER_MAX_BYTES:
        raise HTTPException(status_code=413, detail="Ảnh bìa vượt quá giới hạn 5 MB.")
    detected = _detect_image_type(data)
    if detected is None:
        raise HTTPException(status_code=400, detail="Chỉ hỗ trợ ảnh PNG, JPG hoặc WebP.")
    ext, mime = detected
    owner = owner_id(db)
    cover_id = uuid.uuid4().hex[:12]
    key = (
        f"users/{owner}/books/{book.id}/cover-{cover_id}.{ext}"
        if owner
        else f"books/{book.id}/cover-{cover_id}.{ext}"
    )
    upload_file(file_bytes=data, key=key, content_type=mime)
    old_key = book.cover_storage_key
    if old_key and old_key != key:
        try:
            delete_file(old_key)
        except Exception as exc:
            logger.warning("Old cover cleanup failed for book %s: %s", book_id, type(exc).__name__)
    book.cover_storage_key = key
    commit_changes(db)
    db.refresh(book)
    progress_map = _translation_progress_map(db, [book.id])
    return _book_out(book, owner, progress_map.get(book.id))


@router.get("/books/{book_id}/cover")
def get_book_cover(
    book_id: str,
    db: Session = Depends(get_db),
):
    book = owned_book(db, book_id)
    if not book.cover_storage_key:
        raise HTTPException(status_code=404, detail="Book cover not found")
    data = download_file(book.cover_storage_key)
    detected = _detect_image_type(data)
    mime = detected[1] if detected else "application/octet-stream"
    return Response(
        content=data,
        media_type=mime,
        headers={"Cache-Control": "private, max-age=300"},
    )


@router.delete("/books/{book_id}/cover")
def delete_book_cover(
    book_id: str,
    db: Session = Depends(get_db),
):
    book = owned_book(db, book_id)
    owner = owner_id(db)
    old_key = book.cover_storage_key
    if old_key:
        try:
            delete_file(old_key)
        except Exception as exc:
            logger.warning("Cover delete failed for book %s: %s", book_id, type(exc).__name__)
        book.cover_storage_key = None
        commit_changes(db)
        db.refresh(book)
    progress_map = _translation_progress_map(db, [book.id])
    return _book_out(book, owner, progress_map.get(book.id))
