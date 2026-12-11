"""Two-user adversarial checks use real opaque sessions and isolated SQLite."""

import io
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.main import app
from app.models import Book, Chapter, SourceUnit, IngestionJob, TranslationJob
from app.models.translation import TranslationFallbackProposal
from app.routers import storage, retrieval, ingestion

MUTATION = {"X-Folioryn-Request": "1"}


@pytest.fixture
def workspace(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)

    def sessions():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = sessions
    monkeypatch.setenv("PHASE_D1_PRIVATE_ENABLED", "1")
    monkeypatch.setenv("PHASE_C_PRIVATE_ENABLED", "1")
    monkeypatch.setenv("TRANSLATION_JOB_PROVIDER", "ollama")
    monkeypatch.setattr(storage, "upload_file", lambda **kwargs: kwargs["key"])
    monkeypatch.setattr(storage, "index_book", lambda **kwargs: {
        "book_id": kwargs["book_id"], "filename": kwargs["filename"],
        "chapters": 1, "chunks_indexed": 1, "embedding_model": "test"})
    monkeypatch.setattr(ingestion, "TEMP_ROOT", tmp_path)
    monkeypatch.setattr(ingestion, "upload_stream", lambda *args: None)
    monkeypatch.setattr(ingestion, "object_sha256", lambda key: ingestion_hash[0])
    ingestion_hash = [""]
    try:
        with TestClient(app) as alice, TestClient(app) as bob:
            for client, name in ((alice, "alice"), (bob, "bob")):
                response = client.post("/auth/register", json={
                    "email": f"{name}@example.test", "password": "A long test password! 123"},
                    headers=MUTATION)
                assert response.status_code == 201, response.text
                assert response.json()["library_count"] == 0
            yield alice, bob, factory, ingestion_hash
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_empty_library_upload_and_cross_user_denial(workspace, monkeypatch):
    alice, bob, factory, _ = workspace
    assert alice.get("/storage/books").json() == bob.get("/storage/books").json() == []
    response = alice.post("/storage/upload", files={"file": ("mine.txt", io.BytesIO(b"Chapter 1\nMara spoke."))},
                          headers=MUTATION)
    assert response.status_code == 201, response.text
    book_id = response.json()["book"]["id"]
    with factory() as db:
        owner = db.get(Book, book_id).owner_id
        assert owner and db.get(Book, book_id).storage_key.startswith(f"users/{owner}/books/{book_id}/")
    assert "storage_key" not in response.json()["book"]
    assert "normalized_storage_key" not in response.json()["book"]
    assert len(alice.get("/storage/books").json()) == 1
    assert bob.get("/storage/books").json() == []
    assert bob.get(f"/storage/books/{book_id}").status_code == 404
    assert bob.get(f"/books/search?q=Mara&book_id={book_id}").status_code == 404
    assert bob.post("/chat/ask", json={"book_id": book_id, "question": "Who spoke?"},
                    headers=MUTATION).status_code == 404
    assert bob.get(f"/translation/books/{book_id}/chapters").status_code == 404
    assert bob.post(f"/translation/books/{book_id}/glossary", json={
        "source_term": "Mara", "target_language": "Vietnamese", "translation": "Mara",
        "provenance": "test"}, headers=MUTATION).status_code == 404
    assert bob.post("/chat/conversations", json={"book_id": book_id},
                    headers=MUTATION).status_code == 404
    conversation = alice.post("/chat/conversations", json={"book_id": book_id},
                              headers=MUTATION)
    assert conversation.status_code == 201
    assert bob.get(f"/chat/conversations/{conversation.json()['id']}/messages").status_code == 404
    with factory() as db:
        db.add(Book(id=str(uuid.uuid4()), filename="legacy.txt", status="ready"))
        db.commit()
    assert len(alice.get("/storage/books").json()) == 1
    assert len(bob.get("/storage/books").json()) == 0


def test_job_ids_and_ownerless_vectors_are_quarantined(workspace, monkeypatch):
    alice, bob, factory, ingestion_hash = workspace
    raw = b"Chapter 1\n\nMara met Ilya."
    import hashlib
    ingestion_hash[0] = hashlib.sha256(raw).hexdigest()
    response = alice.post("/ingestion/upload", files={"file": ("book.txt", raw)},
                          headers={**MUTATION, "Idempotency-Key": "same-key"})
    assert response.status_code == 202, response.text
    job_id, book_id = response.json()["id"], response.json()["book_id"]
    assert bob.get(f"/ingestion/jobs/{job_id}").status_code == 404
    assert bob.post(f"/ingestion/jobs/{job_id}/cancel", headers=MUTATION).status_code == 404
    second = bob.post("/ingestion/upload", files={"file": ("book.txt", raw)},
                      headers={**MUTATION, "Idempotency-Key": "same-key"})
    assert second.status_code == 202 and second.json()["book_id"] != book_id
    with factory() as db:
        owner = db.get(Book, book_id).owner_id
        other = db.get(Book, second.json()["book_id"]).owner_id
        assert owner and other and owner != other
        db.add(Book(id=str(uuid.uuid4()), filename="orphan.txt", status="ready"))
        db.commit()

    def fake_search(*, question, book_id, limit, owner_id, version_scopes):
        assert owner_id == owner
        assert book_id is None and version_scopes == {}
        return [{"book_id": book_id or "missing", "filename": "orphan.txt",
                 "chapter": 1, "chunk_index": 0, "text": "hidden", "score": 0.9}]

    monkeypatch.setattr(retrieval, "search_book", fake_search)
    assert alice.get("/books/search?q=hidden").json()["results"] == []
    assert bob.get(f"/ingestion/books/{book_id}/chapters/forged/source").status_code == 404


def test_session_csrf_and_translation_job_controls_are_owner_scoped(workspace):
    alice, bob, factory, _ = workspace
    book = alice.post("/storage/upload", files={"file": ("private.txt", b"Chapter 1\nMara waited.")},
                      headers=MUTATION).json()["book"]
    with factory() as db:
        job = TranslationJob(book_id=book["id"], target_language="Vietnamese",
            provider="ollama", model="mock", prompt_version="test", source_hash="x" * 64,
            request_key=str(uuid.uuid4()), status="paused", max_attempts=3,
            max_requests=10, max_tokens=1000, max_cost_microusd=0,
            cost_rate_microusd_per_million=0, max_batch_units=1, total_units=0)
        db.add(job); db.commit(); job_id = job.id
    assert bob.get(f"/translation/jobs/{job_id}").status_code == 404
    assert bob.get(f"/translation/jobs/{job_id}/translations").status_code == 404
    assert bob.get(f"/translation/jobs/{job_id}/proposals").status_code == 404
    assert bob.post(f"/translation/jobs/{job_id}/resume", headers=MUTATION).status_code == 404
    assert bob.post(f"/translation/books/{book['id']}/jobs", json={"target_language":"French"},
                    headers=MUTATION).status_code == 404
    assert alice.post(f"/translation/jobs/{job_id}/resume").status_code == 403
    assert alice.get(f"/translation/jobs/{job_id}").status_code == 200
    assert alice.post("/auth/logout", headers=MUTATION).status_code == 204
    assert alice.get("/storage/books").status_code == 401


def test_fallback_approval_owner_and_duplicate_guard(workspace, monkeypatch):
    from app.services import translation_handoff
    alice, bob, factory, _ = workspace
    book = alice.post("/storage/upload", files={"file": ("handoff.txt", b"Mara crossed the bridge.")},
                      headers=MUTATION).json()["book"]
    job_id, proposal_id = str(uuid.uuid4()), str(uuid.uuid4())
    with factory() as db:
        record = db.get(Book, book["id"])
        assert record.owner_id
        record.status = "ready"
        db.add(TranslationJob(id=job_id, book_id=record.id, target_language="Vietnamese",
            provider="gemini", model="mock-gemini", prompt_version="phase-c-1",
            source_hash="a" * 64, request_key=str(uuid.uuid4()), status="awaiting_fallback_approval",
            desired_state="run", max_attempts=3, max_requests=100, requests_used=3,
            max_tokens=200000, tokens_used=100, max_cost_microusd=500000,
            cost_used_microusd=100, cost_rate_microusd_per_million=1000000,
            max_batch_units=1, total_units=0, completed_units=0, stale_units=0,
            lease_generation=0, provider_policy="gemini_approval", execution_generation=0))
        db.add(TranslationFallbackProposal(id=proposal_id, job_id=job_id,
            execution_generation=0, from_provider="gemini", from_model="mock-gemini",
            to_provider="ollama", to_model="mock-ollama", source_hash="a" * 64,
            reason="provider_unavailable", status="pending",
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
        db.commit()
    monkeypatch.setattr(translation_handoff, "ollama_ready", lambda model: True)
    endpoint = f"/translation/jobs/{job_id}/fallback/{proposal_id}"
    assert bob.get(f"/translation/jobs/{job_id}").status_code == 404
    assert bob.post(endpoint, json={"decision": "approve"}, headers=MUTATION).status_code == 404
    assert alice.post(endpoint, json={"decision": "approve"}, headers=MUTATION).status_code == 200
    assert alice.post(endpoint, json={"decision": "approve"}, headers=MUTATION).status_code == 409


def test_vietnamese_job_and_reader_contract_for_owned_book(workspace, monkeypatch):
    import hashlib
    from app.routers import translation

    alice, _, factory, _ = workspace
    book = alice.post("/storage/upload", files={"file": ("english.txt", b"Mara crossed the bridge.")},
                      headers=MUTATION).json()["book"]
    source = "Mara crossed the bridge."
    chapter_id, unit_id = str(uuid.uuid4()), str(uuid.uuid4())
    with factory() as db:
        record = db.get(Book, book["id"])
        record.status = "ready"
        record.source_language = "en"
        record.normalized_storage_key = "isolated/test/source.txt"
        record.normalized_sha256 = hashlib.sha256(source.encode()).hexdigest()
        db.add(Chapter(id=chapter_id, book_id=book["id"], ordinal=1, title="Chapter 1",
                       source_start=0, source_end=len(source), source_hash=record.normalized_sha256))
        db.add(SourceUnit(id=unit_id, chapter_id=chapter_id, ordinal=1,
                          source_start=0, source_end=len(source), source_hash=record.normalized_sha256))
        db.commit()
    monkeypatch.setattr(translation, "unit_text", lambda *args: source)
    payload = {"target_language": "Vietnamese", "max_requests": 100,
               "max_tokens": 200000, "max_batch_units": 4, "max_attempts": 3}
    created = alice.post(f"/translation/books/{book['id']}/jobs", json=payload, headers=MUTATION)
    assert created.status_code == 202, created.text
    assert created.json()["target_language"] == "Vietnamese"
    reader = alice.get(f"/translation/books/{book['id']}/chapters/{chapter_id}/reader",
                       params={"target_language": "Vietnamese", "offset": 0, "limit": 50})
    assert reader.status_code == 200, reader.text
    assert reader.json()["units"][0]["unit_id"] == unit_id
    with factory() as db:
        db.get(Book, book["id"]).source_language = "vi"
        db.commit()
    duplicate = alice.post(f"/translation/books/{book['id']}/jobs", json=payload, headers=MUTATION)
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == "This book is already in Vietnamese"


def test_local_qdrant_owner_filter_rejects_other_and_ownerless_points(monkeypatch):
    from qdrant_client import QdrantClient, models
    from app.services import retrieval as vectors

    client = QdrantClient(":memory:")
    monkeypatch.setattr(vectors, "_qdrant_client", client)
    monkeypatch.setattr(vectors, "embed_texts", lambda values: [[1.0] + [0.0] * 383 for _ in values])
    vectors.ensure_collection()
    points = [
        models.PointStruct(id=str(uuid.uuid4()), vector=[1.0] + [0.0] * 383,
                           payload={"book_id": str(uuid.uuid4()), "owner_id": owner,
                                    "filename": "private.txt", "chapter": 1,
                                    "chunk_index": index, "text": label})
        for index, (owner, label) in enumerate((("alice", "visible"), ("bob", "hidden"),
                                                (None, "legacy hidden")))
    ]
    client.upsert(vectors.COLLECTION, points=points, wait=True)
    found = vectors.search_book("passage", owner_id="alice", limit=5)
    assert [hit["text"] for hit in found] == ["visible"]


def test_source_citation_requires_owned_book(workspace, monkeypatch):
    alice, bob, factory, _ = workspace
    book_id = alice.post("/storage/upload", files={"file": ("chapter.txt", b"Mara waited.")},
                         headers=MUTATION).json()["book"]["id"]
    chapter_id, unit_id = str(uuid.uuid4()), str(uuid.uuid4())
    with factory() as db:
        db.add(Chapter(id=chapter_id, book_id=book_id, ordinal=1, title="Beginning",
                       source_start=0, source_end=12, source_hash="x" * 64))
        db.add(SourceUnit(id=unit_id, chapter_id=chapter_id, ordinal=1,
                          source_start=0, source_end=12, source_hash="x" * 64))
        db.commit()
    monkeypatch.setattr(ingestion, "unit_text", lambda book, chapter, unit: "Mara waited.")
    path = f"/ingestion/books/{book_id}/units/{unit_id}/source"
    assert bob.get(path).status_code == 404
    response = alice.get(path)
    assert response.status_code == 200 and response.json()["text"] == "Mara waited."


def test_register_password_policy(workspace):
    alice, _, _, _ = workspace
    for weak in ("Short!123", "aaaaaaaaaaaaaaa", "password1234567", "policy123456789"):
        resp = alice.post("/auth/register", json={"email": "policy@example.test", "password": weak}, headers=MUTATION)
        assert resp.status_code == 422, f"Expected 422 for {weak}, got {resp.status_code}"
    # NIST SP 800-63B-4: 15+ char passphrase without forced uppercase/symbol works
    ok = alice.post("/auth/register", json={"email": "policy@example.test", "password": "amber lantern by the quiet lake"}, headers=MUTATION)
    assert ok.status_code == 201, ok.text


def test_update_and_delete_book_ownership_and_cleanup(workspace, monkeypatch):
    from app.models.identity import Conversation
    from app.routers import storage as storage_router

    alice, bob, factory, _ = workspace
    book_id = alice.post("/storage/upload", files={"file": ("story.txt", b"Chapter 1\nHello.")},
                         headers=MUTATION).json()["book"]["id"]

    # Bob cannot update or delete Alice's book
    assert bob.patch(f"/storage/books/{book_id}", json={"title": "Stolen"}, headers=MUTATION).status_code == 404
    assert bob.delete(f"/storage/books/{book_id}", headers=MUTATION).status_code == 404

    # Empty title rejected; valid title + author persisted
    assert alice.patch(f"/storage/books/{book_id}", json={"title": "   "}, headers=MUTATION).status_code == 422
    patched = alice.patch(
        f"/storage/books/{book_id}",
        json={"title": "Edited Title", "author": "Maurice Maeterlinck"},
        headers=MUTATION,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["title"] == "Edited Title"
    assert patched.json()["author"] == "Maurice Maeterlinck"

    # Attach child records (chapter, source unit, conversation) to verify cascade delete
    chapter_id, unit_id, conv_id = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    with factory() as db:
        db.add(Chapter(id=chapter_id, book_id=book_id, ordinal=1, title="Ch 1",
                       source_start=0, source_end=10, source_hash="y" * 64))
        db.add(SourceUnit(id=unit_id, chapter_id=chapter_id, ordinal=1,
                          source_start=0, source_end=10, source_hash="y" * 64))
        db.add(Conversation(id=conv_id, book_id=book_id, title="Q"))
        db.commit()

    deleted_keys, deleted_vectors = [], []
    monkeypatch.setattr(storage_router, "delete_file", lambda key: deleted_keys.append(key))
    monkeypatch.setattr(storage_router, "delete_book_vectors", lambda book_id, owner_id=None: deleted_vectors.append((book_id, owner_id)))

    deleted = alice.delete(f"/storage/books/{book_id}", headers=MUTATION)
    assert deleted.status_code == 204, deleted.text
    assert alice.get(f"/storage/books/{book_id}").status_code == 404
    assert len(deleted_keys) == 1
    assert deleted_vectors and deleted_vectors[0][0] == book_id
    with factory() as db:
        assert db.get(Book, book_id) is None
        assert db.get(Chapter, chapter_id) is None
        assert db.get(SourceUnit, unit_id) is None
        assert db.get(Conversation, conv_id) is None


def test_reader_highlights_crud_and_ownership(workspace):
    alice, bob, factory, _ = workspace
    book_id = alice.post("/storage/upload", files={"file": ("read.txt", b"Chapter 1\nLyra waited.")},
                         headers=MUTATION).json()["book"]["id"]
    chapter_id, unit_id = str(uuid.uuid4()), str(uuid.uuid4())
    with factory() as db:
        db.add(Chapter(id=chapter_id, book_id=book_id, ordinal=1, title="Ch 1",
                       source_start=0, source_end=12, source_hash="z" * 64))
        db.add(SourceUnit(id=unit_id, chapter_id=chapter_id, ordinal=1,
                          source_start=0, source_end=12, source_hash="z" * 64))
        db.commit()

    # Bob cannot read or mutate Alice's highlights
    assert bob.get(f"/translation/books/{book_id}/highlights").status_code == 404
    assert bob.post(
        f"/translation/books/{book_id}/chapters/{chapter_id}/units/{unit_id}/highlight",
        json={"color": "blue"},
        headers=MUTATION,
    ).status_code == 404

    # Alice creates, lists, updates, and deletes her highlight
    created = alice.post(
        f"/translation/books/{book_id}/chapters/{chapter_id}/units/{unit_id}/highlight",
        json={"color": "blue", "note": "Key passage"},
        headers=MUTATION,
    )
    assert created.status_code == 201, created.text
    assert created.json()["unit_id"] == unit_id

    listed = alice.get(f"/translation/books/{book_id}/highlights?chapter_id={chapter_id}")
    assert listed.status_code == 200
    assert len(listed.json()) == 1 and listed.json()[0]["note"] == "Key passage"

    deleted = alice.delete(f"/translation/books/{book_id}/units/{unit_id}/highlight", headers=MUTATION)
    assert deleted.status_code == 204
    assert alice.get(f"/translation/books/{book_id}/highlights?chapter_id={chapter_id}").json() == []


def test_user_settings_export_and_account_deletion(workspace, monkeypatch):
    from app.routers import auth as auth_router

    alice, bob, factory, _ = workspace
    book_id = alice.post("/storage/upload", files={"file": ("mine.txt", b"Chapter 1\nHi.")},
                         headers=MUTATION).json()["book"]["id"]

    # Invalid preference rejected; valid profile update persisted
    assert alice.patch(
        "/auth/me",
        json={"preferences": {"reader_theme": "neon"}},
        headers=MUTATION,
    ).status_code == 422
    updated = alice.patch(
        "/auth/me",
        json={
            "display_name": "Minh Hoàng",
            "preferences": {"reader_theme": "sepia", "reader_font_size": "lg", "always_cite_sources": False},
        },
        headers=MUTATION,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["display_name"] == "Minh Hoàng"
    assert updated.json()["preferences"]["reader_theme"] == "sepia"
    assert updated.json()["preferences"]["always_cite_sources"] is False

    # Export returns only Alice's data
    exported = alice.get("/auth/export")
    assert exported.status_code == 200
    assert len(exported.json()["books"]) == 1
    assert exported.json()["books"][0]["id"] == book_id
    assert bob.get("/auth/export").json()["books"] == []

    # Account deletion requires password and cascades cleanly
    deleted_keys, deleted_vectors = [], []
    monkeypatch.setattr(auth_router, "delete_file", lambda key: deleted_keys.append(key))
    monkeypatch.setattr(auth_router, "delete_book_vectors", lambda book_id, owner_id=None: deleted_vectors.append(book_id))

    assert alice.request("DELETE", "/auth/me", json={"password": "wrong-password"}, headers=MUTATION).status_code == 401
    ok = alice.request("DELETE", "/auth/me", json={"password": "A long test password! 123"}, headers=MUTATION)
    assert ok.status_code == 204, ok.text
    assert alice.get("/auth/me").status_code == 401
    assert len(deleted_keys) == 1
    assert deleted_vectors == [book_id]
    with factory() as db:
        assert db.get(Book, book_id) is None


def test_book_cover_upload_get_delete_and_ownership(workspace, monkeypatch):
    from app.routers import storage as storage_router

    alice, bob, _, _ = workspace
    book_id = alice.post("/storage/upload", files={"file": ("cover-test.txt", b"Chapter 1\nHi.")},
                         headers=MUTATION).json()["book"]["id"]

    covers: dict[str, bytes] = {}
    monkeypatch.setattr(storage_router, "upload_file", lambda file_bytes, key, content_type=None: covers.__setitem__(key, file_bytes))
    monkeypatch.setattr(storage_router, "download_file", lambda key: covers[key])
    monkeypatch.setattr(storage_router, "delete_file", lambda key: covers.pop(key, None))

    # Non-image payload rejected
    bad = alice.post(
        f"/storage/books/{book_id}/cover",
        files={"file": ("bad.svg", b"<svg></svg>", "image/svg+xml")},
        headers=MUTATION,
    )
    assert bad.status_code == 400

    # Valid PNG accepted, readable by owner, blocked for other user
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    uploaded = alice.post(
        f"/storage/books/{book_id}/cover",
        files={"file": ("cover.png", png_bytes, "image/png")},
        headers=MUTATION,
    )
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["cover_url"]

    got = alice.get(f"/storage/books/{book_id}/cover")
    assert got.status_code == 200
    assert got.headers["content-type"].startswith("image/png")
    assert got.content == png_bytes

    assert bob.get(f"/storage/books/{book_id}/cover").status_code in (403, 404)
    assert bob.post(
        f"/storage/books/{book_id}/cover",
        files={"file": ("cover.png", png_bytes, "image/png")},
        headers=MUTATION,
    ).status_code in (403, 404)

    removed = alice.delete(f"/storage/books/{book_id}/cover", headers=MUTATION)
    assert removed.status_code == 200
    assert removed.json()["cover_url"] is None
    assert alice.get(f"/storage/books/{book_id}/cover").status_code == 404


def test_conversation_rename_and_delete_ownership(workspace):
    alice, bob, _, _ = workspace
    book_id = alice.post("/storage/upload", files={"file": ("conv.txt", b"Chapter 1\nHi.")},
                         headers=MUTATION).json()["book"]["id"]
    conv_id = alice.post("/chat/conversations", json={"book_id": book_id, "title": "Initial"},
                         headers=MUTATION).json()["id"]

    assert bob.patch(f"/chat/conversations/{conv_id}", json={"title": "Hacked"}, headers=MUTATION).status_code == 404
    assert bob.delete(f"/chat/conversations/{conv_id}", headers=MUTATION).status_code == 404

    assert alice.patch(f"/chat/conversations/{conv_id}", json={"title": "   "}, headers=MUTATION).status_code == 422
    renamed = alice.patch(f"/chat/conversations/{conv_id}", json={"title": "Renamed Chat"}, headers=MUTATION)
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Renamed Chat"

    listed = alice.get(f"/chat/conversations?book_id={book_id}").json()
    assert [c["title"] for c in listed] == ["Renamed Chat"]

    assert alice.delete(f"/chat/conversations/{conv_id}", headers=MUTATION).status_code == 204
    assert alice.get(f"/chat/conversations?book_id={book_id}").json() == []
