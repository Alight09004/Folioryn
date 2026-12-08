"""Readiness checks for metadata-backed books.

Older /books/index vectors have no PostgreSQL row; keep those IDs readable.
"""

from sqlalchemy.orm import Session

from app.models.book import Book


def is_readable(db: Session, book_id: str) -> bool:
    book = db.get(Book, book_id)
    if book is None or book.status != "ready":
        return False
    return "owner_id" not in db.info or book.owner_id == db.info["owner_id"]
