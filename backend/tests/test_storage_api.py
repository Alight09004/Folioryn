import io
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.main import app
from app.models.book import Book
from app.routers import storage


@pytest.fixture
def api(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    events = []

    def upload_file(*, file_bytes, key, content_type):
        events.append(("r2", key, file_bytes))
        with factory() as session:
            book = session.get(Book, key.split("/")[1])
            assert book.status == "processing"
            session.rollback()
        return key

    def index_book(*, book_id, filename, text):
        events.append(("qdrant", book_id, text))
        with factory() as session:
            assert session.get(Book, book_id).status == "indexing"
            session.rollback()
        return {"book_id": book_id, "filename": filename, "chapters": 1,
                "chunks_indexed": 1, "embedding_model": "test"}

    monkeypatch.setattr(storage, "upload_file", upload_file)
    monkeypatch.setattr(storage, "index_book", index_book)

    def dependency():
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = dependency
    try:
        yield TestClient(app), factory, events
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def send(client, content=b"Chapter 1\nA useful story.", name="story.txt"):
    return client.post("/storage/upload", files={"file": (name, io.BytesIO(content), "text/plain")})


def test_upload_lifecycle_and_ids(api):
    client, factory, events = api
    response = send(client)
    assert response.status_code == 201, response.text
    result = response.json()
    book = result["book"]
    assert book["status"] == "ready"
    assert book["id"] == result["indexing"]["book_id"] == events[1][1]
    assert events[0][1] == book["storage_key"] == f"books/{book['id']}/original.txt"
    with factory() as session:
        assert session.get(Book, book["id"]).status == "ready"
    assert client.get(f"/storage/books/{book['id']}").json()["id"] == book["id"]
    assert client.get("/storage/books/missing").status_code == 404


@pytest.mark.parametrize("content,name,code", [
    (b"", "story.txt", 400), (b" \n\t ", "story.txt", 400),
    (b"\xff", "story.txt", 400), (b"hi", "story.pdf", 400),
    (b"a" * (storage.MAX_FILE_SIZE + 1), "story.txt", 413),
    (b"hi", "no_extension", 400),
])
def test_invalid_uploads_leave_no_metadata(api, content, name, code):
    client, factory, events = api
    assert send(client, content, name).status_code == code
    assert not events
    with factory() as session:
        assert session.query(Book).count() == 0


@pytest.mark.parametrize("stage", ["r2", "qdrant"])
def test_external_failure_preserves_failed_record(api, monkeypatch, stage):
    client, factory, events = api
    def fail(**kwargs):
        raise RuntimeError("secret provider detail")
    monkeypatch.setattr(storage, "upload_file" if stage == "r2" else "index_book", fail)
    response = send(client)
    assert response.status_code == 502
    assert "secret" not in response.text
    with factory() as session:
        book = session.query(Book).one()
        assert book.status == "failed"
        assert book.storage_key == f"books/{book.id}/original.txt"
        assert bool(events) == (stage == "qdrant")


@pytest.mark.parametrize("failed_commit", [1, 2, 3])
def test_commit_failure_at_each_stage(api, failed_commit):
    client, factory, events = api
    class FailingSession(Session):
        commits = 0
        def commit(self):
            self.commits += 1
            if self.commits == failed_commit:
                raise RuntimeError("secret database detail")
            return super().commit()

    failing_factory = sessionmaker(factory.kw["bind"], class_=FailingSession, expire_on_commit=False)
    def dependency():
        with failing_factory() as session:
            yield session
    app.dependency_overrides[get_db] = dependency
    response = send(client)
    assert response.status_code == 503
    assert "secret" not in response.text
    with factory() as session:
        books = session.query(Book).all()
        if failed_commit == 1:
            assert books == []
            assert events == []
        else:
            assert books[0].status == "failed"
            assert len(events) == (1 if failed_commit == 2 else 2)


def test_pagination_keeps_list_shape(api):
    client, factory, _ = api
    for number in range(3):
        assert send(client, f"story {number}".encode()).status_code == 201
    first = client.get("/storage/books?limit=2&offset=0")
    second = client.get("/storage/books?limit=2&offset=2")
    assert isinstance(first.json(), list) and len(first.json()) == 2
    assert isinstance(second.json(), list) and len(second.json()) == 1
    assert {x["id"] for x in first.json()}.isdisjoint({x["id"] for x in second.json()})
    assert client.get("/storage/books?limit=101").status_code == 422


def test_failed_book_is_not_searchable(api, monkeypatch):
    client, factory, _ = api
    book_id = str(uuid.uuid4())
    with factory() as session:
        session.add(Book(id=book_id, filename="failed.txt", status="failed"))
        session.commit()
    assert client.get(f"/books/search?q=hello&book_id={book_id}").status_code == 409
    assert client.post("/chat/ask", json={"question": "What happened?", "book_id": book_id}).status_code == 409


def test_legacy_index_route_tracks_new_books(api, monkeypatch):
    from app.routers import retrieval as retrieval_router
    client, factory, _ = api
    monkeypatch.setattr(retrieval_router, "index_book", storage.index_book)
    response = client.post("/books/index", files={"file": ("legacy.txt", b"story", "text/plain")})
    assert response.status_code == 200, response.text
    with factory() as session:
        book = session.get(Book, response.json()["book_id"])
        assert book.status == "ready"
        assert book.storage_key is None


def test_partial_qdrant_index_is_hidden(api, monkeypatch):
    from qdrant_client import QdrantClient, models
    from app.services import retrieval

    client, factory, _ = api
    qdrant = QdrantClient(":memory:")
    monkeypatch.setattr(retrieval, "_qdrant_client", qdrant)
    monkeypatch.setattr(retrieval, "embed_texts", lambda texts: [[1.0] + [0.0] * 383 for _ in texts])

    def partial_index(*, book_id, filename, text):
        retrieval.ensure_collection()
        qdrant.upsert(retrieval.COLLECTION, points=[models.PointStruct(
            id=str(uuid.uuid4()), vector=[1.0] + [0.0] * 383,
            payload={"book_id": book_id, "filename": filename, "text": text},
        )])
        raise RuntimeError("simulated partial upsert")

    monkeypatch.setattr(storage, "index_book", partial_index)
    response = send(client)
    assert response.status_code == 502
    with factory() as session:
        book = session.query(Book).one()
        assert book.status == "failed"
        assert qdrant.count(retrieval.COLLECTION).count == 1
    assert client.get(f"/books/search?q=hello&book_id={book.id}").status_code == 409
    assert client.post("/chat/ask", json={"question": "What happened?", "book_id": book.id}).status_code == 409


def test_index_book_uses_supplied_id_in_qdrant(monkeypatch):
    from qdrant_client import QdrantClient
    from app.services import retrieval

    qdrant = QdrantClient(":memory:")
    monkeypatch.setattr(retrieval, "_qdrant_client", qdrant)
    monkeypatch.setattr(retrieval, "embed_texts", lambda texts: [[1.0] + [0.0] * 383 for _ in texts])
    book_id = str(uuid.uuid4())
    result = retrieval.index_book("unique.txt", "A unique story.", book_id=book_id)
    points, _ = qdrant.scroll(retrieval.COLLECTION, with_payload=True)
    assert result["book_id"] == book_id
    assert points and {point.payload["book_id"] for point in points} == {book_id}


def test_uncertain_final_commit_is_reconciled_to_failed(api):
    client, factory, events = api
    class UncertainSession(Session):
        commits = 0
        def commit(self):
            self.commits += 1
            super().commit()
            if self.commits == 3:
                raise RuntimeError("connection lost after commit")

    uncertain_factory = sessionmaker(factory.kw["bind"], class_=UncertainSession, expire_on_commit=False)
    def dependency():
        with uncertain_factory() as session:
            yield session
    app.dependency_overrides[get_db] = dependency
    assert send(client).status_code == 503
    assert len(events) == 2
    with factory() as session:
        assert session.query(Book).one().status == "failed"
