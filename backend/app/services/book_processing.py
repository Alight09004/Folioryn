"""Short metadata transactions for upload and indexing routes."""

import logging

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models.book import Book
from app.models.identity import Conversation, ConversationMessage, ReaderHighlight
from app.models.ingestion import (
    DocumentBlock,
    ExtractionPage,
    ExtractionRun,
    IngestionJob,
    RetrievalChunk,
    SourceReprocessJob,
    SourceVersion,
)
from app.models.translation import (
    Chapter,
    ChapterSummary,
    ChapterSummaryRevision,
    CharacterFact,
    CharacterFactRevision,
    GlossaryEntry,
    GlossaryRevision,
    SourceUnit,
    TranslationAttempt,
    TranslationFallbackProposal,
    TranslationJob,
    TranslationProposal,
    TranslationProviderSegment,
    TranslationRevision,
    TranslationRun,
    TranslationStaleUnit,
)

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


def delete_book_records(db: Session, book: Book) -> list[str]:
    """Delete a book and all dependent records in topological order, returning storage keys."""
    book_id = book.id
    chapter_ids = select(Chapter.id).where(Chapter.book_id == book_id)
    unit_ids = select(SourceUnit.id).where(SourceUnit.chapter_id.in_(chapter_ids))
    summary_ids = select(ChapterSummary.id).where(ChapterSummary.chapter_id.in_(chapter_ids))
    run_ids = select(TranslationRun.id).where(TranslationRun.chapter_id.in_(chapter_ids))
    job_ids = select(TranslationJob.id).where(TranslationJob.book_id == book_id)
    glossary_ids = select(GlossaryEntry.id).where(GlossaryEntry.book_id == book_id)
    fact_ids = select(CharacterFact.id).where(CharacterFact.book_id == book_id)
    extraction_run_ids = select(ExtractionRun.id).where(ExtractionRun.book_id == book_id)
    conversation_ids = select(Conversation.id).where(Conversation.book_id == book_id)

    storage_keys: set[str] = set()
    for key in (book.storage_key, book.normalized_storage_key, getattr(book, "cover_storage_key", None)):
        if key:
            storage_keys.add(key)
    for norm_key, manifest_key in db.execute(
        select(SourceVersion.normalized_storage_key, SourceVersion.manifest_storage_key).where(SourceVersion.book_id == book_id)
    ):
        if norm_key:
            storage_keys.add(norm_key)
        if manifest_key:
            storage_keys.add(manifest_key)

    # 1. Conversations
    db.execute(delete(ConversationMessage).where(ConversationMessage.conversation_id.in_(conversation_ids)))
    db.execute(delete(Conversation).where(Conversation.book_id == book_id))

    # 2. Translation artifacts
    db.execute(delete(TranslationStaleUnit).where(TranslationStaleUnit.job_id.in_(job_ids)))
    db.execute(delete(TranslationStaleUnit).where(TranslationStaleUnit.unit_id.in_(unit_ids)))
    db.execute(delete(TranslationProposal).where(TranslationProposal.job_id.in_(job_ids)))
    db.execute(delete(TranslationProposal).where(TranslationProposal.chapter_id.in_(chapter_ids)))
    db.execute(delete(TranslationFallbackProposal).where(TranslationFallbackProposal.job_id.in_(job_ids)))
    db.execute(delete(TranslationProviderSegment).where(TranslationProviderSegment.job_id.in_(job_ids)))
    db.execute(delete(TranslationAttempt).where(TranslationAttempt.job_id.in_(job_ids)))
    db.execute(delete(TranslationRevision).where(TranslationRevision.unit_id.in_(unit_ids)))
    db.execute(delete(TranslationRevision).where(TranslationRevision.run_id.in_(run_ids)))
    db.execute(delete(ChapterSummaryRevision).where(ChapterSummaryRevision.summary_id.in_(summary_ids)))
    db.execute(delete(ChapterSummary).where(ChapterSummary.chapter_id.in_(chapter_ids)))
    db.execute(delete(TranslationRun).where(TranslationRun.chapter_id.in_(chapter_ids)))
    db.execute(delete(GlossaryRevision).where(GlossaryRevision.entry_id.in_(glossary_ids)))
    db.execute(delete(GlossaryEntry).where(GlossaryEntry.book_id == book_id))
    db.execute(delete(CharacterFactRevision).where(CharacterFactRevision.fact_id.in_(fact_ids)))
    db.execute(delete(CharacterFact).where(CharacterFact.book_id == book_id))
    db.execute(delete(TranslationJob).where(TranslationJob.book_id == book_id))

    # 3. Ingestion & source structure
    db.execute(delete(ReaderHighlight).where(ReaderHighlight.book_id == book_id))
    db.execute(delete(RetrievalChunk).where(RetrievalChunk.book_id == book_id))
    db.execute(delete(SourceUnit).where(SourceUnit.chapter_id.in_(chapter_ids)))
    db.execute(delete(Chapter).where(Chapter.book_id == book_id))
    db.execute(delete(DocumentBlock).where(DocumentBlock.book_id == book_id))
    db.execute(delete(ExtractionPage).where(ExtractionPage.run_id.in_(extraction_run_ids)))
    db.execute(delete(ExtractionRun).where(ExtractionRun.book_id == book_id))
    db.execute(delete(SourceReprocessJob).where(SourceReprocessJob.book_id == book_id))
    db.execute(delete(SourceVersion).where(SourceVersion.book_id == book_id))
    db.execute(delete(IngestionJob).where(IngestionJob.book_id == book_id))

    # 4. Book record
    db.delete(book)
    commit_changes(db)
    return sorted(storage_keys)
