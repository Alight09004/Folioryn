"""Small, deterministic quality signals for page text candidates.

These signals rank alternatives; they never certify transcription accuracy.
"""

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher


@dataclass(frozen=True)
class TextQuality:
    score: float
    replacement_ratio: float
    alphabetic_ratio: float
    suspicious_token_ratio: float


def assess_text(text: str, confidence: float | None = None) -> TextQuality:
    visible = [ch for ch in text if not ch.isspace()]
    if not visible:
        return TextQuality(0.0, 0.0, 0.0, 1.0)
    replacement = sum(ch == "\ufffd" or unicodedata.category(ch) == "Cc" for ch in visible) / len(visible)
    alphabetic = sum(ch.isalpha() for ch in visible) / len(visible)
    tokens = re.findall(r"\S+", text)
    suspicious = sum(
        len(token) > 18 or (len(token) >= 4 and sum(ch.isalpha() for ch in token) < len(token) / 2)
        for token in tokens
    ) / max(1, len(tokens))
    # Confidence has deliberately little weight: it is often miscalibrated on old print.
    score = max(0.0, min(1.0,
        0.55 * alphabetic + 0.25 * (1 - suspicious) +
        0.15 * (1 - replacement) + 0.05 * ((confidence or 0) / 100)
        - min(0.4, replacement * 3)
    ))
    return TextQuality(score, replacement, alphabetic, suspicious)


def text_agreement(left: str, right: str) -> float:
    """Order-aware agreement after whitespace/punctuation normalization."""
    normalize = lambda value: "".join(ch.casefold() for ch in value if ch.isalnum())
    a, b = normalize(left), normalize(right)
    return SequenceMatcher(None, a, b, autojunk=False).ratio() if a and b else 0.0


def repeated_candidate(left: str, right: str) -> bool:
    """Only collapse alternatives that clearly represent the same visible text."""
    return text_agreement(left, right) >= 0.72


_ENGLISH_FUNCTION_WORDS = frozenset("a an and are as at be been but by for from had has have he her him his i in is it its of on or she that the their them there they this to was were with you your".split())


def english_function_word_ratio(text: str) -> float:
    """Weak lexical signal for English candidates; never a correctness verdict."""
    tokens = re.findall(r"[a-z]+", text.casefold())
    return sum(token in _ENGLISH_FUNCTION_WORDS for token in tokens) / max(1, len(tokens))


def classify_page_role(method: str, blocks: list) -> str:
    """Conservative preflight role; document structure refines front/back matter."""
    if method in {"blank", "illustration"}:
        return method
    text = "\n".join(block.text for block in blocks)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if any(re.fullmatch(r"(?:contents|table of contents)", line, re.I)
           for line in lines[:4]):
        return "table_of_contents"
    if any(re.match(r"^chapter\s+(?:[IVXLC]+|\d+)\b", line, re.I)
           for line in lines[:4]):
        return "chapter_title"
    methods = {block.locator.get("extraction_method") for block in blocks}
    if len(methods - {None}) > 1:
        return "mixed_text_image"
    return "narrative" if len(text) >= 100 and method not in {"uncertain"} else "unknown"
