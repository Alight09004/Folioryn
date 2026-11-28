"""Short metadata transactions for upload and indexing routes."""

import logging

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.book import Book

logger = logging.getLogger(__name__)


def commit_changes(db: Session) -> None:
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.error("Database commit failed: %s", type(exc).__name__)
        raise HTTPException(503, "Failed to save book metadata") from exc


def mark_book_failed(db: Session, book_id: str) -> None:
    try:
        db.rollback()
        book = db.get(Book, book_id)
        if book is not None:
            book.status = "failed"
            db.commit()
    except Exception as exc:
        db.rollback()
        logger.error("Failed to update book status for %s: %s", book_id, type(exc).__name__)
