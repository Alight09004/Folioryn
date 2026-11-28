"""Explicit opt-in migration smoke test; requires a confirmed isolated Neon endpoint."""

import os
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, inspect, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.core.database import get_db
from app.main import app
from app.models import (Book, Chapter, SourceUnit, ChapterSummary, TranslationRun, TranslationRevision,
                        GlossaryEntry, GlossaryRevision, CharacterFact, CharacterFactRevision)
from app.services import chapter_translation as workflow


def test_isolated_postgres_translation_roundtrip(monkeypatch):
    raw = os.getenv("PHASE_B_TEST_DATABASE_URL")
    expected = os.getenv("PHASE_B_EXPECTED_ENDPOINT")
    if not raw or not expected:
        pytest.skip("Set Phase B isolated Neon endpoint explicitly")
    host = make_url(raw).host or ""
    assert expected != "ep-aged-field-bizqb4wg" and host.startswith(expected + ".")
    assert "-pooler" not in host
    engine = create_engine(make_url(raw).set(drivername="postgresql+psycopg"))
    factory = sessionmaker(engine, expire_on_commit=False)
    book_id = str(uuid.uuid4())
    source = "Chapter 1\nMara met Ilya at the silver gate."
    key = f"phase-b-test/{book_id}/original.txt"
    with engine.connect() as connection:
        assert set(inspect(connection).get_table_names()) >= {
            "books", "chapters", "source_units", "chapter_summaries", "translation_runs", "translation_revisions",
            "glossary_entries", "glossary_revisions", "character_facts", "character_fact_revisions"}
    def dependency():
        with factory() as db:
            yield db
    app.dependency_overrides[get_db] = dependency
    monkeypatch.setattr(workflow, "download_file", lambda requested: source.encode() if requested == key else None)
    monkeypatch.setattr(workflow, "translate_text", lambda text, target_lang, context, provider, model:
                        {"translated_text": "Mara gặp Ilya tại cổng bạc."})
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MODEL", "isolated-test-model")
    try:
        with factory() as db:
            db.add(Book(id=book_id, filename="phase-b-test.txt", storage_key=key, status="ready"))
            db.commit()
        client = TestClient(app)
        chapters = client.get(f"/translation/books/{book_id}/chapters")
        assert chapters.status_code == 200, chapters.text
        chapter_id = chapters.json()[0]["id"]
        response = client.post(f"/translation/books/{book_id}/chapters/{chapter_id}/translate",
                               json={"target_language": "Vietnamese"})
        assert response.status_code == 200 and response.json()["status"] == "complete", response.text
        with factory() as db:
            chapter = db.get(Chapter, chapter_id)
            unit = db.scalar(select(SourceUnit).where(SourceUnit.chapter_id == chapter_id))
            revision = db.scalar(select(TranslationRevision).where(TranslationRevision.unit_id == unit.id))
            assert chapter.book_id == book_id and revision.source_hash == unit.source_hash
            assert revision.provider == "ollama" and revision.model == "isolated-test-model"
    finally:
        app.dependency_overrides.clear()
        with factory() as db:
            chapter_ids = select(Chapter.id).where(Chapter.book_id == book_id)
            unit_ids = select(SourceUnit.id).where(SourceUnit.chapter_id.in_(chapter_ids))
            run_ids = select(TranslationRun.id).where(TranslationRun.chapter_id.in_(chapter_ids))
            entry_ids = select(GlossaryEntry.id).where(GlossaryEntry.book_id == book_id)
            fact_ids = select(CharacterFact.id).where(CharacterFact.book_id == book_id)
            db.execute(delete(TranslationRevision).where(TranslationRevision.run_id.in_(run_ids)))
            db.execute(delete(TranslationRun).where(TranslationRun.id.in_(run_ids)))
            db.execute(delete(ChapterSummary).where(ChapterSummary.chapter_id.in_(chapter_ids)))
            db.execute(delete(SourceUnit).where(SourceUnit.id.in_(unit_ids)))
            db.execute(delete(Chapter).where(Chapter.id.in_(chapter_ids)))
            db.execute(delete(GlossaryRevision).where(GlossaryRevision.entry_id.in_(entry_ids)))
            db.execute(delete(GlossaryEntry).where(GlossaryEntry.id.in_(entry_ids)))
            db.execute(delete(CharacterFactRevision).where(CharacterFactRevision.fact_id.in_(fact_ids)))
            db.execute(delete(CharacterFact).where(CharacterFact.id.in_(fact_ids)))
            db.execute(delete(Book).where(Book.id == book_id))
            db.commit()
        engine.dispose()
