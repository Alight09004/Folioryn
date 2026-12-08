import uuid
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from qdrant_client import QdrantClient, models
# The public embedding model needs no Hugging Face credential. Avoid Xet's
# short-lived token refresh path; an explicit deployment setting can override.
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
from sentence_transformers import SentenceTransformer

from app.services.chunking import chunk_text


BACKEND_DIR = Path(__file__).resolve().parents[2]

COLLECTION = "folioryn_books_local_384"
LEGACY_COLLECTION = "novelmind_books_local_384"
MODEL_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
VECTOR_SIZE = 384

_qdrant_client: QdrantClient | None = None


def get_qdrant_client() -> QdrantClient:
    global _qdrant_client
    if _qdrant_client is None:
        _qdrant_client = QdrantClient(path=str(BACKEND_DIR / "qdrant_storage"))
    return _qdrant_client


class _QdrantProxy:
    def __getattr__(self, name: str) -> Any:
        return getattr(get_qdrant_client(), name)


# Qdrant client proxy: persistent storage, no Docker required
qdrant = _QdrantProxy()


@lru_cache(maxsize=1)
def get_embedding_model() -> SentenceTransformer:
    return SentenceTransformer(MODEL_NAME, device="cpu", token=False)


def ensure_collection():
    client = get_qdrant_client()
    if not client.collection_exists(COLLECTION):
        client.create_collection(
            collection_name=COLLECTION,
            vectors_config=models.VectorParams(
                size=VECTOR_SIZE,
                distance=models.Distance.COSINE,
            ),
        )


def embed_texts(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []

    model = get_embedding_model()
    embeddings = model.encode(
        texts,
        normalize_embeddings=True,
        show_progress_bar=False,
    )
    return embeddings.tolist()


def index_book(filename: str, text: str, book_id: str | None = None) -> dict:
    chunks = chunk_text(text)

    if not chunks:
        raise HTTPException(400, "Document is empty")

    # Legacy /books/index callers may omit the ID; managed uploads supply it.
    book_id = book_id or str(uuid.uuid4())

    ensure_collection()

    client = get_qdrant_client()
    indexed = 0
    for start in range(0, len(chunks), 64):
        batch = chunks[start:start + 64]
        vectors = embed_texts([chunk.text for chunk in batch])
        if len(vectors) != len(batch):
            raise RuntimeError("Embedding batch size mismatch")
        points = [
            models.PointStruct(
                id=str(uuid.uuid5(uuid.NAMESPACE_URL,
                    f"folioryn:{book_id}:legacy:{chunk.chapter}:{chunk.chunk_index}")),
                vector=vector,
                payload={"book_id": book_id, "filename": filename, "chapter": chunk.chapter,
                         "chunk_index": chunk.chunk_index, "start": chunk.start,
                         "end": chunk.end, "text": chunk.text},
            )
            for chunk, vector in zip(batch, vectors)
        ]
        client.upsert(collection_name=COLLECTION, points=points, wait=True)
        indexed += len(points)

    return {
        "book_id": book_id,
        "filename": filename,
        "chapters": len(set(c.chapter for c in chunks)),
        "chunks_indexed": indexed,
        "embedding_model": MODEL_NAME,
    }


def search_book(
    question: str,
    book_id: str | None = None,
    limit: int = 5,
) -> list[dict]:
    client = get_qdrant_client()
    collections = [name for name in (COLLECTION, LEGACY_COLLECTION) if client.collection_exists(name)]
    if not collections:
        return []
    query_vector = embed_texts([question])[0]
    query_filter = None
    if book_id:
        query_filter = models.Filter(must=[models.FieldCondition(
            key="book_id", match=models.MatchValue(value=book_id))])
    results = []
    seen = set()
    for name in collections:
        response = client.query_points(collection_name=name, query=query_vector,
            query_filter=query_filter, limit=limit, with_payload=True)
        for point in response.points:
            payload = point.payload or {}
            identity = (payload.get("book_id"), payload.get("chapter"),
                        payload.get("chunk_index"), payload.get("text"))
            if identity in seen:
                continue
            seen.add(identity)
            results.append({
                "score": round(float(point.score), 4), "book_id": payload.get("book_id"),
                "filename": payload.get("filename"), "chapter": payload.get("chapter"),
                "chunk_index": payload.get("chunk_index"), "text": payload.get("text"),
                "source_start": payload.get("source_start", payload.get("start")),
                "source_end": payload.get("source_end", payload.get("end")),
                "chapter_id": payload.get("chapter_id"),
                "source_unit_ids": payload.get("source_unit_ids", []),
                "canonical_version": payload.get("canonical_version"),
                "source_locator": payload.get("source_locator"),
            })
    return sorted(results, key=lambda item: item["score"], reverse=True)[:limit]
