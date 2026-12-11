import pytest
from app.services import rag
from app.services.rag import (
    REFUSAL,
    AnswerDraft,
    ask_book,
)


def test_answer_draft_schema_enforces_required_fields():
    """Verify that citation_ids is strictly required in the schema sent to Ollama."""
    schema = AnswerDraft.model_json_schema()
    required = schema.get("required", [])
    assert "answer" in required
    assert "sufficient_evidence" in required
    assert "citation_ids" in required


def test_ask_book_answerable_question(monkeypatch):
    """Regression test: answerable question returns answered status and valid citations."""
    mock_retrieved = [
        {
            "score": 0.85,
            "book_id": "test-book-123",
            "filename": "test_book.txt",
            "chapter": 1,
            "chunk_index": 0,
            "text": "One morning, Alice discovered a mysterious letter hidden beneath the floor.",
        },
        {
            "score": 0.50,
            "book_id": "test-book-123",
            "filename": "test_book.txt",
            "chapter": 2,
            "chunk_index": 1,
            "text": "Bob found an old map inside the village library.",
        },
    ]

    monkeypatch.setattr(rag, "search_book", lambda question, book_id, limit: mock_retrieved)
    monkeypatch.setattr(
        rag,
        "generate_answer",
        lambda question, context: AnswerDraft(
            answer="Alice discovered the mysterious letter.",
            sufficient_evidence=True,
            citation_ids=["S1"],
        ),
    )

    result = ask_book("Who discovered the mysterious letter?", "test-book-123")

    assert result["status"] == "answered"
    assert result["answer"] == "Alice discovered the mysterious letter."
    assert len(result["citations"]) == 1
    assert result["citations"][0]["source_id"] == "S1"
    assert result["citations"][0]["chapter"] == 1
    assert result["retrieved_count"] == 2


def test_ask_book_normalizes_bracketed_citation_ids(monkeypatch):
    """Verify that citation IDs with bracket formatting like ['[S1]'] are accepted."""
    mock_retrieved = [
        {
            "score": 0.85,
            "book_id": "test-book-123",
            "filename": "test_book.txt",
            "chapter": 1,
            "chunk_index": 0,
            "text": "Alice found the letter.",
        }
    ]

    monkeypatch.setattr(rag, "search_book", lambda question, book_id, limit: mock_retrieved)
    monkeypatch.setattr(
        rag,
        "generate_answer",
        lambda question, context: AnswerDraft(
            answer="Alice found it.",
            sufficient_evidence=True,
            citation_ids=["[S1]"],
        ),
    )

    result = ask_book("Who found the letter?", "test-book-123")
    assert result["status"] == "answered"
    assert result["citations"][0]["source_id"] == "S1"


def test_ask_book_unanswerable_question_insufficient_evidence(monkeypatch):
    """Regression test: unanswerable question fails closed and returns refusal."""
    mock_retrieved = [
        {
            "score": 0.30,
            "book_id": "test-book-123",
            "filename": "test_book.txt",
            "chapter": 1,
            "chunk_index": 0,
            "text": "Alice lived in a small village beside an ancient forest.",
        }
    ]

    monkeypatch.setattr(rag, "search_book", lambda question, book_id, limit: mock_retrieved)
    monkeypatch.setattr(
        rag,
        "generate_answer",
        lambda question, context: AnswerDraft(
            answer="",
            sufficient_evidence=False,
            citation_ids=[],
        ),
    )

    result = ask_book("What is the capital of France?", "test-book-123")

    assert result["status"] == "insufficient_evidence"
    assert result["answer"] == REFUSAL
    assert result["citations"] == []
    assert result["retrieved_count"] == 1


def test_ask_book_rejects_hallucinated_citations(monkeypatch):
    """Verify that citing non-existent sources (e.g. ['S99']) fails closed."""
    mock_retrieved = [
        {
            "score": 0.70,
            "book_id": "test-book-123",
            "filename": "test_book.txt",
            "chapter": 1,
            "chunk_index": 0,
            "text": "Alice found a letter.",
        }
    ]

    monkeypatch.setattr(rag, "search_book", lambda question, book_id, limit: mock_retrieved)
    monkeypatch.setattr(
        rag,
        "generate_answer",
        lambda question, context: AnswerDraft(
            answer="Invented answer.",
            sufficient_evidence=True,
            citation_ids=["S99"],
        ),
    )

    result = ask_book("Question?", "test-book-123")

    assert result["status"] == "insufficient_evidence"
    assert result["answer"] == REFUSAL
    assert result["citations"] == []


def test_ask_book_uses_translated_text_for_llm_and_keeps_original_citations(monkeypatch):
    """LLM prompt receives Vietnamese translation when available, while citations stay original."""
    mock_retrieved = [
        {
            "score": 0.91,
            "book_id": "test-book-mul",
            "filename": "hangul9_theme.pdf",
            "chapter": 1,
            "chunk_index": 0,
            "text": "토끼와 거북이 어느 따뜻한 봄날.",
            "source_unit_ids": ["unit-1"],
        }
    ]
    seen_contexts = []

    monkeypatch.setattr(rag, "search_book", lambda question, book_id, limit: mock_retrieved)
    monkeypatch.setattr(
        rag,
        "_load_translated_unit_texts",
        lambda db, unit_ids, target_language="Vietnamese": {"unit-1": "Thỏ và Rùa vào một ngày mùa xuân ấm áp."},
    )

    def fake_generate(question, context):
        seen_contexts.append(context)
        return AnswerDraft(
            answer="Câu chuyện kể về Thỏ và Rùa vào một ngày mùa xuân ấm áp [S1].",
            sufficient_evidence=True,
            citation_ids=["S1"],
        )

    monkeypatch.setattr(rag, "generate_answer", fake_generate)

    result = ask_book("Cuốn sách này nói về điều gì?", "test-book-mul", db=object())

    assert result["status"] == "answered"
    assert "Thỏ và Rùa vào một ngày mùa xuân ấm áp." in seen_contexts[0]
    assert "토끼와 거북이" not in seen_contexts[0]
    assert result["citations"][0]["text"] == "토끼와 거북이 어느 따뜻한 봄날."
    assert result["citations"][0]["translated_excerpt"] == "Thỏ và Rùa vào một ngày mùa xuân ấm áp."
