"""Lightweight in-book lexical BM25 retrieval and Reciprocal Rank Fusion (RRF)."""

import math
import re
from collections import Counter

_LATIN_TOKEN_RE = re.compile(r"[A-Za-zÀ-ỹ0-9]{2,}")
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")


def tokenize_multilingual(text: str) -> list[str]:
    """Tokenize Latin/Vietnamese words and CJK unigrams/bigrams for BM25."""
    lowered = (text or "").lower()
    tokens = _LATIN_TOKEN_RE.findall(lowered)
    cjk_chars = _CJK_CHAR_RE.findall(lowered)
    if cjk_chars:
        tokens.extend(cjk_chars)
        tokens.extend(cjk_chars[i] + cjk_chars[i + 1] for i in range(len(cjk_chars) - 1))
    return tokens


def bm25_rank_passages(
    query: str,
    passages: list[dict],
    text_field: str = "search_text",
    k1: float = 1.5,
    b: float = 0.75,
) -> list[dict]:
    """Score and rank authorized book passages using BM25."""
    query_tokens = tokenize_multilingual(query)
    if not query_tokens or not passages:
        return []

    docs_tokens = [tokenize_multilingual(p.get(text_field) or p.get("text") or "") for p in passages]
    n_docs = len(docs_tokens)
    avgdl = sum(len(d) for d in docs_tokens) / max(1, n_docs)
    if avgdl <= 0:
        return []

    df: Counter[str] = Counter()
    for doc in docs_tokens:
        for term in set(doc):
            df[term] += 1

    scored: list[tuple[float, dict]] = []
    for passage, doc in zip(passages, docs_tokens):
        if not doc:
            continue
        tf = Counter(doc)
        doc_len = len(doc)
        score = 0.0
        for q_tok in query_tokens:
            freq = tf.get(q_tok, 0)
            if freq == 0:
                continue
            doc_freq = df.get(q_tok, 0)
            idf = math.log(1.0 + (n_docs - doc_freq + 0.5) / (doc_freq + 0.5))
            denom = freq + k1 * (1.0 - b + b * (doc_len / avgdl))
            score += idf * (freq * (k1 + 1.0)) / max(1e-9, denom)
        if score > 0:
            item = dict(passage)
            item["lexical_score"] = score
            scored.append((score, item))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored]


def rrf_fuse(
    vector_hits: list[dict],
    lexical_hits: list[dict],
    k: int = 60,
    limit: int = 8,
) -> list[dict]:
    """Fuse vector and lexical rankings using Reciprocal Rank Fusion."""
    fused: dict[tuple, dict] = {}
    rrf_scores: dict[tuple, float] = {}

    def _hit_key(hit: dict) -> tuple:
        uids = tuple(hit.get("source_unit_ids") or ())
        if uids:
            return ("units", hit.get("book_id"), uids)
        return ("span", hit.get("book_id"), hit.get("chapter"), hit.get("source_start"), hit.get("source_end"))

    for rank, hit in enumerate(vector_hits, start=1):
        key = _hit_key(hit)
        rrf_scores[key] = rrf_scores.get(key, 0.0) + 1.0 / (k + rank)
        if key not in fused:
            fused[key] = dict(hit)

    for rank, hit in enumerate(lexical_hits, start=1):
        key = _hit_key(hit)
        rrf_scores[key] = rrf_scores.get(key, 0.0) + 1.0 / (k + rank)
        if key not in fused:
            fused[key] = dict(hit)

    ordered_keys = sorted(rrf_scores.keys(), key=lambda item: rrf_scores[item], reverse=True)[:limit]
    results = []
    for key in ordered_keys:
        item = fused[key]
        item["rrf_score"] = rrf_scores[key]
        results.append(item)
    return results
