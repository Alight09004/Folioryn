"""Adaptive question routing and provider-aware token budgeting for Book RAG."""

import os
import re

_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_CHAPTER_NUM_RE = re.compile(r"(?:chương|chapter|phần)\s+(\d+)", re.IGNORECASE)


def estimate_tokens(text: str) -> int:
    """Conservative script-aware token estimate (Latin ~3.4 chars/tok, CJK ~1.4 chars/tok)."""
    if not text:
        return 0
    cjk_count = len(_CJK_CHAR_RE.findall(text))
    non_cjk_count = max(0, len(text) - cjk_count)
    return max(1, int(non_cjk_count / 3.4 + cjk_count / 1.4) + 1)


def model_context_budget(provider: str | None = None) -> int:
    """Return available prompt-evidence token budget after reserving system, history, schema, and output."""
    active = (provider or os.getenv("LLM_PROVIDER", "ollama")).lower().strip()
    if active == "gemini":
        return int(os.getenv("GEMINI_RAG_EVIDENCE_TOKENS", "12000"))
    num_ctx = int(os.getenv("OLLAMA_RAG_NUM_CTX", "8192"))
    # Reserve: ~950 system + schema, 1024 output, ~500 history, ~400 safety margin.
    return max(1800, num_ctx - 2874)


def extract_chapter_ordinal(question: str) -> int | None:
    match = _CHAPTER_NUM_RE.search(question or "")
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def classify_question_intent(question: str) -> str:
    q = (question or "").lower()
    if any(k in q for k in ("mở đầu", "đầu truyện", "khởi đầu", "phần đầu", "opening", "beginning")):
        return "opening"
    if any(k in q for k in ("kết thúc", "kết cục", "cuối truyện", "đoạn cuối", "ending", "how does it end")):
        return "ending"
    if any(k in q for k in ("nếu ", "liệu ", "giả sử", "what if")):
        return "counterfactual"
    if extract_chapter_ordinal(q) is not None and any(k in q for k in ("tóm tắt", "nội dung", "summary", "nói về")):
        return "chapter_summary"
    if any(k in q for k in ("nhân vật", "characters", "who is", "who are", "những ai", "kể về ai")):
        return "characters"
    if any(
        k in q
        for k in (
            "tóm tắt",
            "summary",
            "summarize",
            "ý nghĩa",
            "nghĩa là gì",
            "biểu tượng",
            "chủ đề",
            "thông điệp",
            "theme",
            "meaning",
            "nói về cái gì",
            "nói về điều gì",
            "nội dung chính",
            "kể về gì",
            "what is this book about",
        )
    ):
        return "summary_or_theme"
    return "factual"


def can_use_short_book_path(total_tokens: int, budget_tokens: int) -> bool:
    return 0 < total_tokens <= budget_tokens
