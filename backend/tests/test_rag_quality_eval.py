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


def test_valid_source_locator_does_not_prove_claim_support(monkeypatch):
    monkeypatch.setattr(rag, "search_book", lambda **kwargs: LAST_LEAF_CHUNKS)
    monkeypatch.setattr(
        rag,
        "generate_answer",
        lambda question, context: AnswerDraft(
            answer="Johnsy sinh năm 1987 [S1].",
            sufficient_evidence=True,
            citation_ids=["S1"],
        ),
    )
    result = ask_book("Johnsy sinh năm nào?", "book-leaf")
    assert result["status"] == "insufficient_evidence"
    assert result["claim_supported"] is False
    assert result["locator_verified"] is False


def test_cjk_sentence_is_not_mistaken_for_short_fragment():
    assert not rag._is_incomplete_or_degenerate_answer(
        "Ai đã vẽ chiếc lá?", "老贝尔曼在暴风雨的夜晚把最后一片常春藤叶画在了墙上。"
    )


def test_chapter_summary_uses_requested_chapter_units(monkeypatch):
    units = [dict(LAST_LEAF_CHUNKS[0], chapter=number, chunk_index=number,
                  source_unit_ids=[f"unit-{number}"]) for number in (1, 2, 3, 4)]
    monkeypatch.setattr(rag, "_load_book_units_for_rag", lambda *args: units)
    monkeypatch.setattr(rag, "search_book", lambda **kwargs: units[:2])
    seen = {}
    def draft(question, context):
        seen["context"] = context
        return AnswerDraft(answer="Chapter three contains the expected passage [S1].",
                           sufficient_evidence=True, citation_ids=["S1"])
    monkeypatch.setattr(rag, "generate_answer", draft)
    result = ask_book("Tóm tắt chương 3", "book-leaf")
    assert result["status"] == "answered"
    assert result["citations"][0]["chapter"] == 3
    assert "Chapter: 1" not in seen["context"]


@pytest.mark.parametrize("question,answer,evidence", [
    ("Tên cha ruột của Sue là gì?", "Cha Sue là Johnsy [S1].",
     "Sue cared for Johnsy while she was ill."),
    ("Tác giả viết sách ở thành phố nào?", "Ông viết ở thành phố cổ [S1].",
     "Minh entered the old city with a clock."),
    ("Bà ngoại tên thật là gì?", "Bà tên là Rose [S1].",
     "The grandmother opened the door for the visitor."),
    ("Tên khai sinh của bà ngoại là gì?", "Tên bà là Rose [S1].",
     "The grandmother opened the door for the visitor."),
    ("Người viết đã sáng tác truyện tại thành phố nào?", "Ở thành phố cổ [S1].",
     "Minh entered the old city with a clock."),
])
def test_unstated_relationship_is_not_supported(question, answer, evidence):
    assert rag._assess_claim_support(question, answer, [evidence]) is False


def test_numeric_question_rejects_tangential_answer_without_quantity():
    assert rag._assess_claim_support(
        "Johnsy sinh vào năm nào?", "Johnsy sống ở Greenwich Village [S1].",
        ["Johnsy lived with Sue in Greenwich Village."],
    ) is False


def test_omitted_prompt_source_cannot_be_cited(monkeypatch):
    giant = dict(LAST_LEAF_CHUNKS[0], text="A storm crossed the city. " * 1000)
    other = dict(LAST_LEAF_CHUNKS[1], text="Behrman painted the leaf in the storm.")
    seen = {}
    hits = [giant] + [dict(other, chunk_index=i,
                           text=other["text"] + (f" Unique passage {i}." * 100))
                      for i in range(2, 11)]
    monkeypatch.setattr(rag, "search_book", lambda **kwargs: hits)
    monkeypatch.setattr(rag, "model_context_budget", lambda: 1800)
    def fake_generate(question, context):
        seen["context"] = context
        return AnswerDraft(answer="Behrman painted the leaf [S10].",
                           sufficient_evidence=True, citation_ids=["S10"])
    monkeypatch.setattr(rag, "generate_answer", fake_generate)
    result = ask_book("Who painted the leaf?", "book-leaf")
    assert "[S1]" in seen["context"] and "[S10]" not in seen["context"]
    assert len(seen["context"]) < 7000
    assert result["status"] == "insufficient_evidence"


def test_exact_claim_needs_matching_cited_evidence_span(monkeypatch):
    monkeypatch.setattr(rag, "search_book", lambda **kwargs: [LAST_LEAF_CHUNKS[1]])
    monkeypatch.setattr(rag, "generate_answer", lambda question, context: AnswerDraft(
        answer="Old Behrman was a painter who lived on the first floor. [S1]",
        sufficient_evidence=True, citation_ids=["S1"],
    ))
    monkeypatch.setattr(rag, "_extract_evidence_span", lambda *args, **kwargs: {
        "excerpt": "Sue and Johnsy lived upstairs in the studio.",
        "evidence_text": "Sue and Johnsy lived upstairs in the studio.",
        "evidence_start": None, "evidence_end": None, "precision": "sentence",
    })
    result = ask_book("Who was Behrman?", "book-leaf")
    assert result["status"] == "answered"
    assert result["claim_supported"] is None
    assert result["grounding_level"] == "evidence_linked"


def test_intent_classification_for_character_and_overview_paraphrases():
    assert rag._classify_question_intent("Nhân vật chính là ai?") == "characters"
    assert rag._classify_question_intent("Ai là nhân vật trung tâm?") == "characters"
    assert rag._classify_question_intent("Cuốn sách kể về ai?") == "characters"
    assert rag._classify_question_intent("Cuốn sách này đang nói về điều gì?") == "summary_or_theme"
    assert rag._classify_question_intent("Tác phẩm này nói về cái gì?") == "summary_or_theme"
    assert rag._classify_question_intent("Tóm tắt truyện này.") == "summary_or_theme"


def test_evidence_span_extraction_and_ambiguous_offset_safety():
    long_passage = (
        "Il était une fois une petite fille de village. "
        "Sa mère lui donna une galette et un petit pot de beurre. "
        "Le Loup la trompa dans le bois et dévora le Petit Chaperon rouge à la fin. "
        "Personne ne vint la secourir."
    )
    translated_passage = (
        "Ngày xửa ngày xưa có một cô bé ở làng nọ. "
        "Mẹ cô bé đưa cho cô một chiếc bánh galette và một hũ bơ nhỏ. "
        "Con Sói đã lừa cô bé trong rừng và ăn thịt Cô bé quàng khăn đỏ ở cuối truyện. "
        "Không một ai đến cứu cô bé cả."
    )
    ev = rag._extract_evidence_span(
        long_passage,
        answer="Sói đã lừa cô bé trong rừng và ăn thịt Cô bé quàng khăn đỏ ở cuối truyện [S1].",
        question="Ai là kẻ lừa cô bé?",
        prompt_text=translated_passage,
        source_start=100,
    )
    assert ev["precision"] == "span"
    assert "Le Loup la trompa" in ev["evidence_text"]
    assert len(ev["excerpt"]) < len(long_passage)
    assert ev["evidence_start"] == 100 + long_passage.index(ev["evidence_text"])
    assert ev["evidence_end"] == ev["evidence_start"] + len(ev["evidence_text"])

    repeated = "Le Loup frappa à la porte. Le Loup frappa à la porte. Elle ouvrit."
    ev_ambig = rag._extract_evidence_span(
        repeated,
        answer="Con sói gõ cửa.",
        question="Chuyện gì xảy ra?",
        source_start=0,
    )
    assert ev_ambig["precision"] == "sentence"
    assert ev_ambig["evidence_start"] is None
    assert ev_ambig["evidence_end"] is None


def test_citation_deduplication_and_cross_version_isolation(monkeypatch):
    variant_perrault = [
        {
            "score": 0.92,
            "book_id": "book-perrault",
            "filename": "perrault.pdf",
            "chapter": 1,
            "chunk_index": 0,
            "source_start": 0,
            "source_end": 180,
            "source_locator": {"page": 1},
            "text": "Le Petit Chaperon rouge rencontra le Loup. Le Loup arriva chez la mère-grand et dévora le Petit Chaperon rouge.",
        },
        {
            "score": 0.90,
            "book_id": "book-perrault",
            "filename": "perrault.pdf",
            "chapter": 1,
            "chunk_index": 0,
            "source_start": 0,
            "source_end": 180,
            "source_locator": {"page": 1},
            "text": "Le Petit Chaperon rouge rencontra le Loup. Le Loup arriva chez la mère-grand et dévora le Petit Chaperon rouge.",
        },
    ]
    variant_grimm = [
        {
            "score": 0.92,
            "book_id": "book-grimm",
            "filename": "grimm.pdf",
            "chapter": 1,
            "chunk_index": 0,
            "source_start": 0,
            "source_end": 140,
            "source_locator": {"page": 1},
            "text": "Rotkäppchen wurde vom Wolf verschluckt, aber ein Jäger kam vorbei und rettete sie.",
        }
    ]

    assert "Never import plot events, characters, or endings from external knowledge" in rag.SYSTEM_PROMPT

    monkeypatch.setattr(rag, "search_book", lambda question, book_id, limit: variant_perrault if book_id == "book-perrault" else variant_grimm)
    monkeypatch.setattr(
        rag,
        "generate_answer",
        lambda question, context: AnswerDraft(
            answer="Trong bản truyện này, không có người thợ săn nào đến cứu cô bé [S1] [S2].",
            sufficient_evidence=True,
            citation_ids=["S1", "S2"],
        )
        if "perrault.pdf" in context and "Jäger" not in context
        else AnswerDraft(
            answer="Một người thợ săn đã đi ngang qua và giải cứu cô bé [S1].",
            sufficient_evidence=True,
            citation_ids=["S1"],
        ),
    )

    res_p = ask_book("Cô bé có được thợ săn cứu không?", "book-perrault")
    assert res_p["status"] == "answered"
    assert "không có người thợ săn" in res_p["answer"]
    assert len(res_p["citations"]) == 1  # Deduplicated identical canonical span

    res_g = ask_book("Cô bé có được thợ săn cứu không?", "book-grimm")
    assert res_g["status"] == "answered"
    assert "giải cứu cô bé" in res_g["answer"]


def test_adaptive_routing_opening_ending_chapter_and_token_budget():
    from app.services.rag_routing import (
        can_use_short_book_path,
        classify_question_intent,
        estimate_tokens,
        extract_chapter_ordinal,
        model_context_budget,
    )

    assert classify_question_intent("Tóm tắt phần mở đầu") == "opening"
    assert classify_question_intent("Kết thúc của truyện như thế nào?") == "ending"
    assert classify_question_intent("Tóm tắt chương 2") == "chapter_summary"
    assert extract_chapter_ordinal("Tóm tắt chương 2") == 2
    assert estimate_tokens("吾輩は猫である。") > estimate_tokens("Hello.")
    assert model_context_budget("ollama") >= 4000
    assert can_use_short_book_path(3000, 5000) is True
    assert can_use_short_book_path(12000, 5000) is False


def test_bm25_lexical_retrieval_and_rrf_fusion():
    from app.services.lexical_retrieval import bm25_rank_passages, rrf_fuse

    passages = [
        {"book_id": "b1", "chapter": 1, "source_start": 0, "source_end": 80, "source_unit_ids": ["u1"], "search_text": "Il était une fois une petite fille appelée le Petit Chaperon rouge."},
        {"book_id": "b1", "chapter": 1, "source_start": 80, "source_end": 180, "source_unit_ids": ["u2"], "search_text": "Le Loup la trompa dans la forêt et dévora la grand-mère."},
    ]
    lex = bm25_rank_passages("Loup forêt", passages)
    assert lex and lex[0]["source_unit_ids"] == ["u2"]
    fused = rrf_fuse([passages[0], passages[1]], lex, limit=2)
    assert len(fused) == 2


def test_pdf_soft_linebreak_normalization_rejects_one_word_fragments():
    broken_pdf = (
        "Il était une fois une petite fille de village.\n"
        "Un jour, sa mère lui dit d'apporter une galette et un petit pot de beurre que ma mère vous\n"
        "envoie.\n"
        "après,"
    )
    ev = rag._extract_evidence_span(
        broken_pdf,
        answer="Mẹ cô bé bảo mang bánh và bơ cho bà ngoại [S1].",
        question="Mẹ cô bé dặn gì?",
        source_start=0,
    )
    assert ev["evidence_text"] != "envoie."
    assert ev["evidence_text"] != "après,"
    assert len(ev["evidence_text"].split()) >= 4


def test_benchmark_v2_dataset_has_48_annotated_cases():
    import json
    from pathlib import Path

    data = json.loads((Path(__file__).resolve().parent / "eval_datasets" / "rag_benchmark_v2.json").read_text(encoding="utf-8"))
    assert len(data["cases"]) >= 48
    categories = {c["category"] for c in data["cases"]}
    assert {"whole_book_summary", "opening_summary", "ending", "character_identification", "cross_version_contamination", "abstention"}.issubset(categories)
