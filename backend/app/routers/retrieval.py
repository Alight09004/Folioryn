import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, UploadFile, File, HTTPException, Query, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.auth import owner_id, owned_book
from app.models.book import Book
from app.services.book_processing import commit_changes, mark_book_failed
from app.services.book_access import is_readable
from app.services.retrieval import index_book, search_book
from app.services.citation_provenance import locator_for_span
from app.services.storage import upload_file


router = APIRouter(prefix="/books", tags=["Book Retrieval"])

MAX_FILE_SIZE = 2 * 1024 * 1024
logger = logging.getLogger(__name__)


@router.post("/index")
def index_uploaded_book(file: UploadFile = File(...), db: Session = Depends(get_db)):
    if (not file.filename or len(file.filename) > 255
            or any(ord(c) < 32 for c in file.filename)
            or Path(file.filename.replace("\\", "/")).name != file.filename
            or not file.filename.lower().endswith(".txt")):
        raise HTTPException(
            status_code=400,
            detail="Only TXT files are supported",
        )

    raw = file.file.read(MAX_FILE_SIZE + 1)

    if len(raw) > MAX_FILE_SIZE:
        raise HTTPException(413, "File is too large")

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(
            400,
            "File must use UTF-8 encoding",
        )

    if not text.strip():
        raise HTTPException(400, "Document is empty")

    book_id = str(uuid.uuid4())
    owner = owner_id(db)
    storage_key = f"users/{owner}/books/{book_id}/original.txt" if owner else None
    book = Book(
        id=book_id, filename=file.filename, title=Path(file.filename).stem,
        size_bytes=len(raw), character_count=len(text), status="processing", owner_id=owner,
        storage_key=storage_key,
    )
    db.add(book)
    commit_changes(db)

    if storage_key:
        try:
            upload_file(file_bytes=raw, key=storage_key, content_type="text/plain; charset=utf-8")
        except Exception as exc:
            mark_book_failed(db, book_id)
            raise HTTPException(502, "Source upload failed") from exc

    book.status = "indexing"
    try:
        commit_changes(db)
    except HTTPException:
        mark_book_failed(db, book_id)
        raise

    try:
        args = {"filename": file.filename, "text": text, "book_id": book_id}
        if owner:
            args["owner_id"] = owner
        result = index_book(**args)
        if result["book_id"] != book_id or result["chunks_indexed"] <= 0:
            raise RuntimeError("Invalid indexing result")
    except Exception as exc:
        mark_book_failed(db, book_id)
        logger.error("Indexing failed for book %s: %s", book_id, type(exc).__name__)
        raise HTTPException(502, "Failed to index book") from exc

    book.chunk_count = result["chunks_indexed"]
    book.chapter_count = result["chapters"]
    book.status = "ready"
    try:
        commit_changes(db)
    except HTTPException:
        mark_book_failed(db, book_id)
        raise
    return result


@router.get("/search")
def search(
    q: str = Query(min_length=2),
    book_id: str | None = None,
    limit: int = Query(default=5, ge=1, le=10),
    db: Session = Depends(get_db),
):
    if book_id:
        owned_book(db, book_id)
        readable = is_readable(db, book_id)
        db.rollback()
        if not readable:
            raise HTTPException(409, "Book is not ready")

    owner = owner_id(db)
    args = {"question": q, "book_id": book_id, "limit": limit}
    if book_id:
        active_book = db.get(Book, book_id)
        if active_book.canonical_version:
            args["canonical_version"] = active_book.canonical_version
    if owner:
        args["owner_id"] = owner
    if not book_id:
        books = db.scalars(select(Book).where(Book.owner_id == owner,
            Book.status == "ready").limit(100)).all()
        args["version_scopes"] = {item.id: item.canonical_version for item in books}
    results = search_book(**args)
    if not book_id:
        results = [item for item in results if item.get("book_id") and is_readable(db, item["book_id"])
                   and item.get("canonical_version") == db.get(Book, item["book_id"]).canonical_version]
    for item in results:
        item["source_locator"] = locator_for_span(db, item["book_id"],
            item.get("canonical_version"), item.get("source_start"),
            item.get("source_end"), item.get("source_locator"))
    return {
        "query": q,
        "results": results,
    }
