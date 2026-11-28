import json
import os
from pathlib import Path
from unittest.mock import MagicMock, patch
from dotenv import load_dotenv
import pytest
from fastapi import HTTPException

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from app.services import rag
from app.services.rag import (
    REFUSAL,
    AnswerDraft,
    ask_book,
    generate_answer,
    generate_answer_gemini,
)


def test_gemini_missing_api_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(HTTPException) as exc_info:
        generate_answer_gemini("Question?", "Context")
    assert exc_info.value.status_code == 503
    assert "GEMINI_API_KEY is not configured" in exc_info.value.detail


def test_gemini_structured_generation_mocked(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-mock")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

    mock_response = MagicMock()
    mock_response.text = json.dumps({
        "answer": "Alice found the hidden letter.",
        "sufficient_evidence": True,
        "citation_ids": ["S1"],
    })

    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = mock_response

    with patch("google.genai.Client", return_value=mock_client):
        draft = generate_answer_gemini(
            question="Who found the letter?",
            context="[S1] Alice found the hidden letter.",
        )

    assert isinstance(draft, AnswerDraft)
    assert draft.answer == "Alice found the hidden letter."
    assert draft.sufficient_evidence is True
    assert draft.citation_ids == ["S1"]
    assert mock_client.models.generate_content.called


def test_gemini_distinguishes_error_codes(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-mock")

    from google.genai.errors import ServerError, ClientError

    mock_client = MagicMock()

    # Test 503 Server Unavailable
    mock_client.models.generate_content.side_effect = ServerError(503, {"error": {"message": "Service unavailable"}})
    with patch("google.genai.Client", return_value=mock_client):
        with pytest.raises(HTTPException) as exc_info:
            generate_answer_gemini("Question?", "Context")
        assert exc_info.value.status_code == 503
        assert "temporarily unavailable" in exc_info.value.detail

    # Test 404 Model Not Found
    mock_client.models.generate_content.side_effect = ClientError(404, {"error": {"message": "Model not found"}})
    with patch("google.genai.Client", return_value=mock_client):
        with pytest.raises(HTTPException) as exc_info:
            generate_answer_gemini("Question?", "Context")
        assert exc_info.value.status_code == 404
        assert "not found or deprecated" in exc_info.value.detail

    # Test 429 Quota Exceeded
    mock_client.models.generate_content.side_effect = ClientError(429, {"error": {"message": "Quota exceeded"}})
    with patch("google.genai.Client", return_value=mock_client):
        with pytest.raises(HTTPException) as exc_info:
            generate_answer_gemini("Question?", "Context")
        assert exc_info.value.status_code == 429
        assert "quota or rate limit" in exc_info.value.detail


def test_ask_book_provider_switch_to_gemini(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-mock")

    mock_retrieved = [
        {
            "score": 0.90,
            "book_id": "gemini-test-book",
            "filename": "test_book.txt",
            "chapter": 1,
            "chunk_index": 0,
            "text": "Alice discovered a mysterious letter beneath the wooden floor.",
        }
    ]

    monkeypatch.setattr(rag, "search_book", lambda question, book_id, limit: mock_retrieved)
    monkeypatch.setattr(
        rag,
        "generate_answer_gemini",
        lambda question, context: AnswerDraft(
            answer="Alice discovered the mysterious letter.",
            sufficient_evidence=True,
            citation_ids=["S1"],
        ),
    )

    result = ask_book("Who discovered the letter?", "gemini-test-book")

    assert result["status"] == "answered"
    assert result["answer"] == "Alice discovered the mysterious letter."
    assert len(result["citations"]) == 1
    assert result["citations"][0]["source_id"] == "S1"


def test_ask_book_gemini_refusal_on_insufficient_evidence(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")

    mock_retrieved = [
        {
            "score": 0.40,
            "book_id": "gemini-test-book",
            "filename": "test_book.txt",
            "chapter": 2,
            "chunk_index": 0,
            "text": "Bob found an old map inside the village library.",
        }
    ]

    monkeypatch.setattr(rag, "search_book", lambda question, book_id, limit: mock_retrieved)
    monkeypatch.setattr(
        rag,
        "generate_answer_gemini",
        lambda question, context: AnswerDraft(
            answer="",
            sufficient_evidence=False,
            citation_ids=[],
        ),
    )

    result = ask_book("What is the speed of light?", "gemini-test-book")

    assert result["status"] == "insufficient_evidence"
    assert result["answer"] == REFUSAL
    assert result["citations"] == []


def test_ask_book_fallback_to_ollama_when_gemini_fails(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("FALLBACK_TO_OLLAMA", "true")

    mock_retrieved = [
        {
            "score": 0.90,
            "book_id": "gemini-test-book",
            "filename": "test_book.txt",
            "chapter": 1,
            "chunk_index": 0,
            "text": "Alice discovered a mysterious letter.",
        }
    ]

    monkeypatch.setattr(rag, "search_book", lambda question, book_id, limit: mock_retrieved)
    # Gemini raises 503
    monkeypatch.setattr(
        rag,
        "generate_answer_gemini",
        MagicMock(side_effect=HTTPException(status_code=503, detail="Gemini high demand")),
    )
    # Ollama succeeds as fallback
    monkeypatch.setattr(
        rag,
        "generate_answer_ollama",
        lambda question, context: AnswerDraft(
            answer="Alice from Ollama fallback.",
            sufficient_evidence=True,
            citation_ids=["S1"],
        ),
    )

    result = ask_book("Who discovered the letter?", "gemini-test-book")
    assert result["status"] == "answered"
    assert result["answer"] == "Alice from Ollama fallback."


def test_real_gemini_call_if_credentials_available():
    """Verify one real Gemini API call if credentials and network are available."""
    if os.getenv("RUN_LIVE_GEMINI_TESTS") != "1":
        pytest.skip("Live Gemini calls require RUN_LIVE_GEMINI_TESTS=1")
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        pytest.skip("GEMINI_API_KEY not configured in environment")

    context = (
        "[S1]\n"
        "Book: test_book.txt\n"
        "Chapter: 1\n"
        "Text:\n"
        "Alice discovered a mysterious letter hidden beneath the wooden floor of her house."
    )
    question = "Who discovered the mysterious letter?"

    try:
        draft = generate_answer_gemini(question=question, context=context, model="gemini-3.5-flash-lite")
        assert isinstance(draft, AnswerDraft)
        assert draft.sufficient_evidence is True
        assert "Alice" in draft.answer
        assert any("S1" in cid for cid in draft.citation_ids)
    except HTTPException as e:
        if e.status_code == 503:
            pytest.skip(f"Gemini API currently experiencing high demand: {e.detail}")
        raise
