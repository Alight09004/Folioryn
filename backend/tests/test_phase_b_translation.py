import hashlib
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.main import app
from app.models import Book, Chapter, SourceUnit, TranslationRevision
from app.services import chapter_translation as workflow


STORY = ("Chapter 1\nMara called Ilya the Warden. He answered, 'The silver gate is open.'\n\n"
         "Mara remembered the Warden and the silver gate.\n"
         "Chapter 2\nIlya became captain. Mara now addressed Ilya as Captain. The silver gate closed.\n")


@pytest.fixture
def api(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    book_id = str(uuid.uuid4())
    key = f"books/{book_id}/original.txt"
    with factory() as db:
        db.add(Book(id=book_id, filename="literary.txt", storage_key=key, status="ready"))
        db.commit()
    monkeypatch.setattr(workflow, "download_file", lambda storage_key: STORY.encode() if storage_key == key else None)
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MODEL", "fixture-model")
    # Phase B's direct chapter route is intentionally gated when the Phase C
    # worker is enabled; keep this legacy regression independent of local .env.
    monkeypatch.setenv("PHASE_C_PRIVATE_ENABLED", "0")

    def dependency():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = dependency
    try:
        yield TestClient(app), factory, book_id, monkeypatch
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_stable_segmentation_and_source_positions():
    book_id = str(uuid.uuid4())
    first, second = workflow.segment(STORY, book_id), workflow.segment(STORY, book_id)
    assert [(c.id, [u.id for u in us]) for c, us in first] == [(c.id, [u.id for u in us]) for c, us in second]
    assert len(first) == 2
    assert "".join(STORY[u.source_start:u.source_end] for _, units in first for u in units) == STORY
    for _, units in first:
        for unit in units:
            assert unit.source_hash == hashlib.sha256(STORY[unit.source_start:unit.source_end].encode()).hexdigest()


def test_memory_revision_temporal_precedence_and_resume(api):
    client, factory, book_id, monkeypatch = api
    chapters = client.get(f"/translation/books/{book_id}/chapters").json()
    assert len(chapters) == 2
    c1, c2 = [c["id"] for c in chapters]
    summary = client.put(f"/translation/books/{book_id}/chapters/{c1}/summary", json={
        "target_language": "Vietnamese", "summary": "The gate opened before Mara met Ilya.",
        "approval": "approved", "provenance": "reader"})
    assert summary.status_code == 200, summary.text
    assert client.get(f"/translation/books/{book_id}/chapters/{c1}/summary").json()[0]["version"] == 1
    glossary = client.post(f"/translation/books/{book_id}/glossary", json={
        "source_term": "silver gate", "target_language": "Vietnamese", "translation": "cổng bạc",
        "locked": True, "approval": "approved", "provenance": "editor"})
    assert glossary.status_code == 201, glossary.text
    entry_id = glossary.json()["id"]
    corrected = client.put(f"/translation/books/{book_id}/glossary/{entry_id}", json={
        "translation": "cổng bạc", "locked": True, "approval": "approved", "provenance": "reviewer"})
    assert corrected.json()["version"] == 2
    assert len(client.get(f"/translation/books/{book_id}/glossary/{entry_id}/revisions").json()) == 2
    def fact(key, value, start, until=None, approval="approved"):
        response = client.post(f"/translation/books/{book_id}/characters", json={
            "character_name": "Ilya", "fact_kind": "address", "fact_key": key, "fact_value": value,
            "valid_from": start, "valid_until": until, "approval": approval, "provenance": "reader"})
        assert response.status_code == 201, response.text
        return response.json()["id"]
    old = fact("Mara-to-Ilya", "Warden", 1, 1)
    fact("Mara-to-Ilya", "Captain", 2)
    pronoun = client.post(f"/translation/books/{book_id}/characters", json={
        "character_name": "Ilya", "fact_kind": "pronoun", "fact_key": "narration",
        "fact_value": "he/him", "valid_from": 1, "valid_until": 1,
        "approval": "approved", "provenance": "reader"})
    assert pronoun.status_code == 201
    changed = client.post(f"/translation/books/{book_id}/characters", json={
        "character_name": "Ilya", "fact_kind": "pronoun", "fact_key": "narration",
        "fact_value": "they/them", "valid_from": 2,
        "approval": "approved", "provenance": "reader"})
    assert changed.status_code == 201
    relationship = client.post(f"/translation/books/{book_id}/characters", json={
        "character_name": "Mara", "fact_kind": "relationship", "fact_key": "Ilya",
        "fact_value": "former ward, now captain", "valid_from": 2,
        "approval": "approved", "provenance": "reader"})
    assert relationship.status_code == 201
    fact("uncertain", "His Majesty", 1, approval="suggested")
    assert client.get(f"/translation/books/{book_id}/characters/{old}/revisions").status_code == 200
    contexts = []
    def fake(source, target_lang, context, provider, model):
        contexts.append(context)
        assert provider == "ollama" and model == "fixture-model"
        return {"translated_text": "cổng bạc. " + source}
    monkeypatch.setattr(workflow, "translate_text", fake)
    first = client.post(f"/translation/books/{book_id}/chapters/{c1}/translate", json={
        "target_language": "Vietnamese", "max_units": 1})
    assert first.status_code == 200, first.text
    calls = len(contexts)
    second = client.post(f"/translation/books/{book_id}/chapters/{c1}/translate", json={
        "target_language": "Vietnamese", "max_units": 20})
    assert second.status_code == 200 and second.json()["status"] == "complete"
    assert len(contexts) >= calls
    assert "Warden" in contexts[0] and "he/him" in contexts[0] and "His Majesty" not in contexts[0]
    before = len(contexts)
    assert client.post(f"/translation/books/{book_id}/chapters/{c1}/translate", json={
        "target_language": "Vietnamese"}).json()["status"] == "complete"
    assert len(contexts) == before
    assert client.post(f"/translation/books/{book_id}/chapters/{c2}/translate", json={
        "target_language": "Vietnamese"}).status_code == 200
    assert "Captain" in contexts[-1] and "they/them" in contexts[-1]
    assert "gate opened" in contexts[-1]
    assert "former ward, now captain" in contexts[-1]
    assert "Warden" not in contexts[-1] and "he/him" not in contexts[-1]
    rows = client.get(f"/translation/books/{book_id}/chapters/{c1}/translations?target_language=Vietnamese").json()
    assert len(rows) == second.json()["total_units"]
    assert all(entry_id in r["memory_snapshot"] for r in rows)
    correction = client.post(f"/translation/books/{book_id}/chapters/{c1}/units/{rows[0]['unit_id']}/corrections",
        json={"target_language": "Vietnamese", "translated_text": "Bản dịch đã sửa."})
    assert correction.status_code == 201 and correction.json()["revision"] == 2
    with factory() as db:
        assert db.scalars(select(TranslationRevision)).all()


def test_failure_saves_prior_unit_and_resumes(api):
    client, factory, book_id, monkeypatch = api
    monkeypatch.setattr(workflow, "MAX_UNIT_CHARS", 50)
    chapter_id = client.get(f"/translation/books/{book_id}/chapters").json()[0]["id"]
    calls = 0
    def flaky(source, target_lang, context, provider, model):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("secret provider failure")
        return {"translated_text": "translated " + source}
    monkeypatch.setattr(workflow, "translate_text", flaky)
    response = client.post(f"/translation/books/{book_id}/chapters/{chapter_id}/translate", json={
        "target_language": "Vietnamese", "max_units": 20})
    assert response.status_code == 502 and "secret" not in response.text
    rows = client.get(f"/translation/books/{book_id}/chapters/{chapter_id}/translations?target_language=Vietnamese").json()
    assert len(rows) == 1
    resumed = client.post(f"/translation/books/{book_id}/chapters/{chapter_id}/translate", json={
        "target_language": "Vietnamese", "max_units": 20})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "complete"
    rows = client.get(f"/translation/books/{book_id}/chapters/{chapter_id}/translations?target_language=Vietnamese").json()
    assert len({r["unit_id"] for r in rows}) == len(rows) == resumed.json()["total_units"]


def test_invalid_response_and_provider_pin(api):
    client, factory, book_id, monkeypatch = api
    chapter_id = client.get(f"/translation/books/{book_id}/chapters").json()[0]["id"]
    monkeypatch.setattr(workflow, "translate_text", lambda *a, **kw: {"translated_text": ""})
    response = client.post(f"/translation/books/{book_id}/chapters/{chapter_id}/translate", json={
        "target_language": "Vietnamese"})
    assert response.status_code == 502
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    response = client.post(f"/translation/books/{book_id}/chapters/{chapter_id}/translate", json={
        "target_language": "Vietnamese"})
    assert response.status_code == 409


def test_locked_term_violation_is_not_persisted(api):
    client, factory, book_id, monkeypatch = api
    chapter_id = client.get(f"/translation/books/{book_id}/chapters").json()[0]["id"]
    response = client.post(f"/translation/books/{book_id}/glossary", json={
        "source_term": "silver gate", "target_language": "Vietnamese",
        "translation": "cổng bạc", "locked": True, "approval": "approved", "provenance": "editor"})
    assert response.status_code == 201
    monkeypatch.setattr(workflow, "translate_text", lambda *a, **kw: {"translated_text": "A gate."})
    response = client.post(f"/translation/books/{book_id}/chapters/{chapter_id}/translate", json={
        "target_language": "Vietnamese"})
    assert response.status_code == 502
    assert client.get(f"/translation/books/{book_id}/chapters/{chapter_id}/translations?target_language=Vietnamese").json() == []
