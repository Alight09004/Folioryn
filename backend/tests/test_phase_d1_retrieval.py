import uuid

from qdrant_client import QdrantClient, models

from app.services import retrieval


def test_legacy_collection_still_searchable_when_new_collection_exists(monkeypatch):
    client = QdrantClient(":memory:")
    monkeypatch.setattr(retrieval, "_qdrant_client", client)
    monkeypatch.setattr(retrieval, "embed_texts", lambda texts: [[0.1] * 384 for _ in texts])
    for name in (retrieval.COLLECTION, retrieval.LEGACY_COLLECTION):
        client.create_collection(name, vectors_config=models.VectorParams(
            size=384, distance=models.Distance.COSINE))
    old_id = str(uuid.uuid4())
    client.upsert(collection_name=retrieval.LEGACY_COLLECTION, points=[
        models.PointStruct(id=str(uuid.uuid4()), vector=[0.1] * 384,
            payload={"book_id": old_id, "filename": "old.txt", "chapter": 1,
                     "chunk_index": 0, "text": "A legacy passage."})])
    search = retrieval.search_book("legacy", book_id=old_id)
    assert search
    assert search[0]["book_id"] == old_id


def test_more_than_fifty_legacy_chunks_index_in_batches_without_duplicates(monkeypatch):
    client = QdrantClient(":memory:")
    monkeypatch.setattr(retrieval, "_qdrant_client", client)
    monkeypatch.setattr(retrieval, "embed_texts", lambda texts: [[0.1] * 384 for _ in texts])
    text = "Chapter 1\n" + "Mara and Ilya crossed the harbor. " * 1800
    book_id = str(uuid.uuid4())
    first = retrieval.index_book("long.txt", text, book_id=book_id)
    assert first["chunks_indexed"] > 50
    before = client.count(retrieval.COLLECTION, exact=True).count
    second = retrieval.index_book("long.txt", text, book_id=book_id)
    assert second["chunks_indexed"] == first["chunks_indexed"]
    assert client.count(retrieval.COLLECTION, exact=True).count == before
