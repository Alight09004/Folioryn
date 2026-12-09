"""Deterministic evaluation and regression tests for Folioryn Book RAG quality, truncation, and citations."""

from types import SimpleNamespace
import pytest

from app.services import rag
from app.services.rag import (
    INCOMPLETE_FALLBACK,
    REFUSAL,
    AnswerDraft,
    ask_book,
    clean_excerpt_text,
)


LAST_LEAF_CHUNKS = [
    {
        "score": 0.72,
        "book_id": "book-leaf",
        "filename": "the-last-leaf.pdf",
        "chapter": 1,
        "chunk_index": 1,
        "source_start": 100,
        "source_end": 450,
        "source_locator": {"format": "pdf", "page": 2},
        "text": "T h e L a s t L e a f\n\nSue and Johnsy lived at the top of a building with three floors. Doctors called the sickness Pneumonia.",
    },
    {
        "score": 0.65,
        "book_id": "book-leaf",
        "filename": "the-last-leaf.pdf",
        "chapter": 1,
        "chunk_index": 8,
        "source_start": 2100,
        "source_end": 2500,
        "source_locator": {"format": "pdf", "page": 4},
        "text": "Old Behrman was a painter who lived on the first floor. He was a fierce old man.",
    },
    {
        "score": 0.68,
        "book_id": "book-leaf",
        "filename": "the-last-leaf.pdf",
        "chapter": 1,
        "chunk_index": 13,
        "source_start": 3800,
        "source_end": 4200,
        "source_locator": {"format": "pdf", "page": 6},
        "text": "O . H e n r y\n\nJohnsy again com-\nmanded that she be allowed to see. Seeing the last leaf still there, she realized it was a sin to want to die.",
    },
    {
        "score": 0.75,
        "book_id": "book-leaf",
        "filename": "the-last-leaf.pdf",
        "chapter": 1,
        "chunk_index": 16,
        "source_start": 4900,
        "source_end": 5300,
        "source_locator": {"format": "pdf", "page": 7},
        "text": "Dear, it is Behrman's great masterpiece—he painted it there the night that the last leaf fell.",
    },
]


def test_clean_excerpt_text_removes_pdf_artifacts():
    raw = "O . H e n r y\n\nJohnsy com- manded that gen-\ntleman to look at T h e L a s t L e a f."
    cleaned = clean_excerpt_text(raw)
    assert "com- manded" not in cleaned
    assert "commanded" in cleaned
    assert "gentleman" in cleaned
    assert "T h e L a s t L e a f" not in cleaned
    assert not cleaned.startswith("O . H e n r y")


@pytest.mark.parametrize(
    "bad_answer",
    [
        "Tác phẩm này là",
        "Old Behrman",
        "Sue và Johnsy",
        "Chiếc lá cuối cùng tượng trưng cho và",
    ],
)
def test_incomplete_or_fragment_answers_never_marked_answered(monkeypatch, bad_answer):
    monkeypatch.setattr(rag, "search_book", lambda **kwargs: LAST_LEAF_CHUNKS)
    monkeypatch.setattr(
        rag,
        "generate_answer",
        lambda question, context: AnswerDraft(
            answer=bad_answer,
            sufficient_evidence=True,
            citation_ids=["S1"],
        ),
    )

    result = ask_book("Chiếc lá cuối cùng trong tác phẩm này nghĩa là gì?", "book-leaf")
    assert result["status"] == "incomplete_generation"
    assert result["answer"] == INCOMPLETE_FALLBACK
    assert result["citations"] == []


def test_ollama_length_truncation_returns_incomplete_generation(monkeypatch):
    class FakeOllamaClient:
        def __init__(self, host, timeout):
            pass

        def chat(self, **kwargs):
            return SimpleNamespace(
                done_reason="length",
                message=SimpleNamespace(
                    content='{"answer": "Tác phẩm này là", "sufficient_evidence": true, "citation_ids": ["S1"]}'
                ),
            )

    monkeypatch.setattr(rag, "OllamaClient", FakeOllamaClient)
    monkeypatch.setattr(rag, "search_book", lambda **kwargs: LAST_LEAF_CHUNKS)
    monkeypatch.setenv("LLM_PROVIDER", "ollama")

    result = ask_book("Chiếc lá cuối cùng nghĩa là gì?", "book-leaf")
    assert result["status"] == "incomplete_generation"
    assert result["citations"] == []


def test_inline_citations_and_chronological_context_order(monkeypatch):
    # Return chunks out of reading order to verify reading-order sorting in context
    shuffled = [LAST_LEAF_CHUNKS[3], LAST_LEAF_CHUNKS[0], LAST_LEAF_CHUNKS[2], LAST_LEAF_CHUNKS[1]]
    captured = {}

    def fake_generate(question, context):
        captured["context"] = context
        return AnswerDraft(
            answer="Hai nhân vật chính là Sue và Johnsy [S1], còn ông Behrman là họa sĩ sống ở tầng dưới [S2] đã vẽ chiếc lá cuối cùng [S4].",
            sufficient_evidence=True,
            citation_ids=["S1", "S2", "S3", "S4"],
        )

    monkeypatch.setattr(rag, "search_book", lambda **kwargs: shuffled)
    monkeypatch.setattr(rag, "generate_answer", fake_generate)

    result = ask_book("Cuốn sách này có những nhân vật nào?", "book-leaf")
    assert result["status"] == "answered"
    # Inline citations [S1], [S2], [S4] should be kept; unused S3 should be excluded
    assert [c["source_id"] for c in result["citations"]] == ["S1", "S2", "S4"]
    # Context should place chunk 1 (S1) before chunk 16 (S4)
    assert captured["context"].index("[S1]") < captured["context"].index("[S4]")


def test_counterfactual_distinguishes_facts_from_unstated_outcome(monkeypatch):
    monkeypatch.setattr(rag, "search_book", lambda **kwargs: LAST_LEAF_CHUNKS)
    monkeypatch.setattr(
        rag,
        "generate_answer",
        lambda question, context: AnswerDraft(
            answer=(
                "Tác phẩm không kể điều gì chắc chắn sẽ xảy ra nếu ông Behrman không vẽ chiếc lá, "
                "nhưng việc nhìn thấy chiếc lá vẫn còn trên tường đã giúp Johnsy nhận ra mình muốn sống tiếp [S3]."
            ),
            sufficient_evidence=True,
            citation_ids=["S3"],
        ),
    )

    result = ask_book(
        "Nếu ông Behrman không vẽ chiếc lá cuối cùng, liệu Johnsy có hồi phục không?",
        "book-leaf",
    )
    assert result["status"] == "answered"
    assert len(result["citations"]) == 1
    assert result["citations"][0]["source_locator"]["page"] == 6


def test_conversation_history_included_in_context_when_provided(monkeypatch):
    captured = {}

    def fake_generate(question, context):
        captured["context"] = context
        return AnswerDraft(
            answer="Ông ấy sống ở tầng một của tòa nhà và là một họa sĩ già [S2].",
            sufficient_evidence=True,
            citation_ids=["S2"],
        )

    monkeypatch.setattr(rag, "search_book", lambda **kwargs: LAST_LEAF_CHUNKS)
    monkeypatch.setattr(rag, "generate_answer", fake_generate)

    result = ask_book(
        "Ông ấy sống ở đâu?",
        "book-leaf",
        history=[
            {"role": "user", "content": "Ai đã vẽ chiếc lá cuối cùng?"},
            {"role": "assistant", "content": "Ông Behrman đã vẽ chiếc lá cuối cùng."},
        ],
    )
    assert result["status"] == "answered"
    assert "RECENT CONVERSATION" in captured["context"]
    assert "Ông Behrman" in captured["context"]


def test_unanswerable_question_fails_closed(monkeypatch):
    monkeypatch.setattr(rag, "search_book", lambda **kwargs: LAST_LEAF_CHUNKS)
    monkeypatch.setattr(
        rag,
        "generate_answer",
        lambda question, context: AnswerDraft(
            answer="",
            sufficient_evidence=False,
            citation_ids=[],
        ),
    )

    result = ask_book("Nhân vật chính sinh năm bao nhiêu?", "book-leaf")
    assert result["status"] == "insufficient_evidence"
    assert result["answer"] == REFUSAL
    assert result["citations"] == []
