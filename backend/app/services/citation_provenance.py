"""Describe a canonical source span without claiming the wrong PDF page."""

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DocumentBlock


def locator_for_span(db: Session, book_id: str, version: str | None,
                     start: int | None, end: int | None,
                     fallback: dict | None) -> dict | None:
    if not version or start is None or end is None or start >= end:
        return fallback
    blocks = db.scalars(select(DocumentBlock).where(
        DocumentBlock.book_id == book_id,
        DocumentBlock.canonical_version == version,
        DocumentBlock.source_start < end,
        DocumentBlock.source_end > start,
    ).order_by(DocumentBlock.ordinal)).all()
    if not blocks:
        return fallback
    return locator_from_blocks(blocks, start, end, fallback)


def locator_from_blocks(blocks: list[DocumentBlock], start: int, end: int,
                        fallback: dict | None) -> dict | None:
    pages = []
    for block in blocks:
        if block.source_start >= end or block.source_end <= start:
            continue
        locator = json.loads(block.locator_json)
        page = locator.get("page")
        if isinstance(page, int) and page > 0 and page not in pages:
            pages.append(page)
    if len(pages) <= 1:
        return fallback
    result = dict(fallback or {})
    result.pop("page", None)
    result["page_start"] = min(pages)
    result["page_end"] = max(pages)
    result["location_precision"] = "page_range"
    return result
