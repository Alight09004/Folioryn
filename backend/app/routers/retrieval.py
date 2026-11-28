import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, UploadFile, File, HTTPException, Query, Depends
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.models.book import Book
from app.services.book_processing import commit_changes, mark_book_failed
from app.services.book_access import is_readable
from app.services.retrieval import index_book, search_book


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
    book = Book(
        id=book_id, filename=file.filename, title=Path(file.filename).stem,
        size_bytes=len(raw), character_count=len(text), status="processing",
    )
    db.add(book)
    commit_changes(db)

    book.status = "indexing"
    try:
        commit_changes(db)
    except HTTPException:
        mark_book_failed(db, book_id)
        raise

    try:
        result = index_book(filename=file.filename, text=text, book_id=book_id)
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
        readable = is_readable(db, book_id)
        db.rollback()
        if not readable:
            raise HTTPException(409, "Book is not ready")

    results = search_book(question=q, book_id=book_id, limit=limit)
    if not book_id:
        results = [item for item in results if item.get("book_id") and is_readable(db, item["book_id"])]
    return {
        "query": q,
        "results": results,
    }
