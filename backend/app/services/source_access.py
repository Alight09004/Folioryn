"""Verified canonical chapter slices with a legacy TXT fallback."""

import hashlib
from functools import lru_cache

from fastapi import HTTPException

from app.models.book import Book
from app.models.translation import Chapter
from app.services.storage import download_file, download_range


def full_text(book: Book) -> str:
    key = book.normalized_storage_key or book.storage_key
    if not key:
        raise HTTPException(409, "Book has no source object")
    try:
        text = download_file(key).decode("utf-8-sig")
    except UnicodeError as exc:
        raise HTTPException(409, "Stored source is not UTF-8") from exc
    if book.normalized_sha256 and hashlib.sha256(text.encode("utf-8")).hexdigest() != book.normalized_sha256:
        raise HTTPException(409, "Stored normalized source changed")
    return text


@lru_cache(maxsize=8)
def _canonical_chapter(key: str, version: str, byte_start: int, byte_end: int, expected_hash: str) -> str:
    raw = download_range(key, byte_start, byte_end)
    try:
        text = raw.decode("utf-8")
    except UnicodeError as exc:
        raise HTTPException(409, "Stored chapter is not UTF-8") from exc
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != expected_hash:
        raise HTTPException(409, "Stored chapter source changed")
    return text


def chapter_text(book: Book, chapter: Chapter) -> str:
    if book.normalized_storage_key and chapter.source_byte_start is not None and chapter.source_byte_end is not None:
        key = book.normalized_storage_key
        if chapter.canonical_version and chapter.canonical_version != book.canonical_version:
            # Immutable canonical object keys retain historical citation text.
            prefix, marker, suffix = key.partition("/canonical/")
            if not marker or "/" not in suffix:
                raise HTTPException(409, "Historical source artifact is unavailable")
            key = f"{prefix}/canonical/{chapter.canonical_version}/source.txt"
        return _canonical_chapter(key, chapter.canonical_version or "",
            chapter.source_byte_start, chapter.source_byte_end, chapter.source_hash)
    text = full_text(book)[chapter.source_start:chapter.source_end]
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != chapter.source_hash:
        raise HTTPException(409, "Stored chapter source changed")
    return text


def unit_text(book: Book, chapter: Chapter, unit) -> str:
    source = chapter_text(book, chapter)[unit.source_start - chapter.source_start:
                                         unit.source_end - chapter.source_start]
    if hashlib.sha256(source.encode("utf-8")).hexdigest() != unit.source_hash:
        raise HTTPException(409, "Stored translation unit changed")
    return source
