import math
import pytest
from qdrant_client import QdrantClient

from app.services import retrieval
from app.services.retrieval import (
    COLLECTION,
    MODEL_NAME,
    VECTOR_SIZE,
    embed_texts,
    get_embedding_model,
    index_book,
    search_book,
)


def test_embedding_model_caching():
    model1 = get_embedding_model()
    model2 = get_embedding_model()
    assert model1 is model2
    assert model1.device.type == "cpu"


def test_embed_texts():
    assert embed_texts([]) == []

    sentences = [
        "Alice discovered a mysterious letter.",
        "Alice found a secret message.",
        "The planet revolves around the Sun.",
    ]
    embeddings = embed_texts(sentences)

    assert len(embeddings) == 3
    for vec in embeddings:
        assert len(vec) == VECTOR_SIZE
        # Check normalization: L2 norm should be approximately 1.0
        norm = math.sqrt(sum(x * x for x in vec))
        assert pytest.approx(norm, abs=1e-3) == 1.0

    # Semantic similarity: sentence 0 and 1 should have higher cosine sim than 0 and 2
    def dot_product(v1, v2):
        return sum(a * b for a, b in zip(v1, v2))

    sim_0_1 = dot_product(embeddings[0], embeddings[1])
    sim_0_2 = dot_product(embeddings[0], embeddings[2])
    assert sim_0_1 > sim_0_2


def test_index_and_search_book_with_local_embeddings(monkeypatch):
    # Use isolated in-memory Qdrant client to avoid locking disk storage during tests
    in_memory_client = QdrantClient(":memory:")
    monkeypatch.setattr(retrieval, "_qdrant_client", in_memory_client)

    sample_text = (
        "Chapter 1\n"
        "Alice discovered a mysterious antique letter inside an old oak desk in the study.\n"
        "Chapter 2\n"
        "Astronomers observed the distant celestial bodies orbiting the golden star."
    )

    index_result = index_book(filename="demo_novel.txt", text=sample_text)

    assert index_result["filename"] == "demo_novel.txt"
    assert index_result["chapters"] == 2
    assert index_result["chunks_indexed"] >= 2
    assert index_result["embedding_model"] == MODEL_NAME
    assert in_memory_client.collection_exists(COLLECTION)

    book_id = index_result["book_id"]

    # Search query relevant to Chapter 1
    query = "Where did Alice find the hidden letter?"
    search_results = search_book(question=query, book_id=book_id, limit=3)

    assert len(search_results) > 0
    top_result = search_results[0]
    assert top_result["book_id"] == book_id
    assert "letter" in top_result["text"].lower()
    assert top_result["score"] > 0.3
