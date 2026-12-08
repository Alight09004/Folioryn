"""Idempotent, bounded Qdrant batches for canonical documents."""

import json

from qdrant_client import models

from app.services.retrieval import COLLECTION, embed_texts, ensure_collection, get_qdrant_client, with_qdrant


@with_qdrant
def upsert_batch(book, text: str, chunks: list, chapters: dict[str, int]) -> None:
    if not chunks or len(chunks) > 64:
        raise ValueError("Index batch must contain 1–64 chunks")
    vectors = embed_texts([text[c.source_start:c.source_end] for c in chunks])
    if len(vectors) != len(chunks):
        raise RuntimeError("Embedding batch size mismatch")
    ensure_collection()
    points = []
    for chunk, vector in zip(chunks, vectors):
        locator = json.loads(chunk.locator_json)
        points.append(models.PointStruct(id=chunk.id, vector=vector, payload={
            "book_id": book.id, "owner_id": book.owner_id, "filename": book.filename,
            "chapter": chapters[chunk.chapter_id], "chapter_id": chunk.chapter_id,
            "chunk_index": chunk.ordinal - 1, "start": chunk.source_start,
            "end": chunk.source_end, "source_start": chunk.source_start,
            "source_end": chunk.source_end, "canonical_version": chunk.canonical_version,
            "source_unit_ids": locator.get("unit_ids", []),
            "source_locator": locator.get("source", {}),
            "document_role": locator.get("role", "main"),
            "text": text[chunk.source_start:chunk.source_end],
        }))
    client = get_qdrant_client()
    client.upsert(collection_name=COLLECTION, points=points, wait=True)
    verify_ids([c.id for c in chunks])


@with_qdrant
def verify_ids(ids: list[str]) -> None:
    client = get_qdrant_client()
    found = client.retrieve(collection_name=COLLECTION, ids=ids,
                            with_payload=False, with_vectors=False)
    if {str(point.id) for point in found} != set(ids):
        raise RuntimeError("Vector batch is incomplete")
