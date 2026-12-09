import uuid
import os
import threading
import time
from functools import lru_cache, wraps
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
_configured_qdrant_path = Path(os.getenv("QDRANT_PATH", "qdrant_storage"))
QDRANT_PATH = (_configured_qdrant_path if _configured_qdrant_path.is_absolute()
               else BACKEND_DIR / _configured_qdrant_path).resolve()

COLLECTION = "folioryn_books_local_384"
LEGACY_COLLECTION = "novelmind_books_local_384"
MODEL_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
VECTOR_SIZE = 384

_qdrant_client: QdrantClient | None = None
_owned_client: QdrantClient | None = None
_qdrant_guard = threading.RLock()


def _remote_qdrant_url() -> str | None:
    url = (os.getenv("QDRANT_URL") or "").strip()
    return url or None


def get_qdrant_client() -> QdrantClient:
    global _qdrant_client, _owned_client
    remote_url = _remote_qdrant_url()
    if remote_url:
        if _qdrant_client is None:
            api_key = (os.getenv("QDRANT_API_KEY") or "").strip() or None
            _qdrant_client = QdrantClient(url=remote_url, api_key=api_key, timeout=30)
            _owned_client = _qdrant_client
        return _qdrant_client
    if _qdrant_client is None:
        for attempt in range(30):
            try:
                _qdrant_client = QdrantClient(path=str(QDRANT_PATH))
                _owned_client = _qdrant_client
                break
            except RuntimeError as exc:
                if "already accessed by another instance" not in str(exc):
                    raise
                if attempt == 29:
                    raise HTTPException(503, "Local search index is busy; please retry") from exc
                time.sleep(0.2)
    return _qdrant_client


def release_qdrant_client() -> None:
    """Release the embedded-store lock after each API or worker operation."""
    global _qdrant_client, _owned_client
    if _remote_qdrant_url():
        return
    if _qdrant_client is not None and _qdrant_client is _owned_client:
        try:
            _qdrant_client.close()
        finally:
            _qdrant_client = None
            _owned_client = None


def check_qdrant_ready() -> bool:
    """Verify Qdrant reachability without modifying collections."""
    with _qdrant_guard:
        try:
            client = get_qdrant_client()
            client.get_collections()
            return True
        except Exception:
            return False
        finally:
            release_qdrant_client()


def with_qdrant(operation):
    @wraps(operation)
    def wrapped(*args, **kwargs):
        with _qdrant_guard:
            try:
                return operation(*args, **kwargs)
            finally:
                release_qdrant_client()
    return wrapped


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


@with_qdrant
def index_book(filename: str, text: str, book_id: str | None = None,
               owner_id: str | None = None) -> dict:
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
                payload={"book_id": book_id, "owner_id": owner_id, "filename": filename, "chapter": chunk.chapter,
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


@with_qdrant
def search_book(
    question: str,
    book_id: str | None = None,
    limit: int = 5,
    owner_id: str | None = None,
    canonical_version: str | None = None,
    version_scopes: dict[str, str | None] | None = None,
) -> list[dict]:
    client = get_qdrant_client()
    collections = [name for name in (COLLECTION, LEGACY_COLLECTION) if client.collection_exists(name)]
    if not collections:
        return []
    release_qdrant_client()  # Model loading can be slow; do not hold the embedded-store lock.
    query_vector = embed_texts([question])[0]
    client = get_qdrant_client()
    conditions = []
    if owner_id is not None:
        conditions.append(models.FieldCondition(key="owner_id", match=models.MatchValue(value=owner_id)))
    if book_id:
        conditions.append(models.FieldCondition(key="book_id", match=models.MatchValue(value=book_id)))
    if canonical_version:
        conditions.append(models.FieldCondition(key="canonical_version",
            match=models.MatchValue(value=canonical_version)))
    if version_scopes is not None:
        scopes = []
        for scoped_book, scoped_version in version_scopes.items():
            pair = [models.FieldCondition(key="book_id",
                match=models.MatchValue(value=scoped_book))]
            pair.append(models.FieldCondition(key="canonical_version",
                match=models.MatchValue(value=scoped_version)) if scoped_version else
                models.IsEmptyCondition(is_empty=models.PayloadField(key="canonical_version")))
            scopes.append(models.Filter(must=pair))
        if not scopes:
            return []
        conditions.append(models.Filter(should=scopes))
    query_filter = models.Filter(must=conditions) if conditions else None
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


@with_qdrant
def delete_book_vectors(book_id: str, owner_id: str | None = None) -> None:
    """Remove all indexed Qdrant points for a book across active and legacy collections."""
    client = get_qdrant_client()
    conditions = [models.FieldCondition(key="book_id", match=models.MatchValue(value=book_id))]
    if owner_id is not None:
        conditions.append(models.FieldCondition(key="owner_id", match=models.MatchValue(value=owner_id)))
    selector = models.FilterSelector(filter=models.Filter(must=conditions))
    for name in (COLLECTION, LEGACY_COLLECTION):
        if client.collection_exists(name):
            client.delete(collection_name=name, points_selector=selector, wait=True)
