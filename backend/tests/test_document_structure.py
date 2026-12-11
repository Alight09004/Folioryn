"""Synthetic structure guarantees plus an opt-in private Maurice reference."""

import collections
import hashlib
import json
import os
from pathlib import Path

import pytest

from app.services.document_structure import STRUCTURE_VERSION, Heading, pdf_outline, pdf_paragraph_breaks, structure_pdf
from app.services.normalization import build
from app.services.parsers.base import Extraction, ParsedBlock


BOOK_ID = "55c94130-a951-4dc0-bfe3-35dd97d793b5"
SOURCE_HASH = "a" * 64


def _source(pages, headings=(), layout=None):
    blocks = [ParsedBlock(text, "paragraph", {"format": "pdf", "page": number,
        "extraction_method": "native"}) for number, text in enumerate(pages, 1)]
    fingerprint = hashlib.sha256(json.dumps(pages).encode()).hexdigest()
    extracted = structure_pdf(Extraction(blocks, len(blocks), len(blocks),
        pipeline_fingerprint=fingerprint), list(headings), layout)
    return extracted, build(BOOK_ID, SOURCE_HASH, extracted, pipeline_version=STRUCTURE_VERSION)


def test_outline_requires_visible_heading_and_keeps_every_source_line():
    pages = ["Title page", "Contents\nChapter 1\nChapter 2",
             "1\nChapter 1\nFirst paragraph.\nAnother paragraph.",
             "2\nChapter 2\nSecond paragraph."]
    headings = [Heading("Contents", 2, "pdf_outline", "high"),
                Heading("Chapter 1", 3, "pdf_outline", "high"),
                Heading("Chapter 2", 4, "pdf_outline", "high")]
    extracted, canonical = _source(pages, headings)
    assert [c["title"] for c in canonical.chapters] == ["Section 1", "Contents", "Chapter 1", "Chapter 2"]
    assert [c["role"] for c in canonical.chapters] == ["front_matter", "contents", "main", "main"]
    assert "First paragraph." in canonical.text and "Second paragraph." in canonical.text
    assert "Title page" in canonical.text and "Contents" in canonical.text
    assert collections.Counter(u["role"] for u in canonical.units)["page_label"] == 2
    assert all(u["locator"]["page"] in {1, 2, 3, 4} for u in canonical.units)
    assert not extracted.needs_review


def test_incorrect_outline_is_warning_not_fabricated_chapter():
    extracted, canonical = _source(["Preface", "Actual prose."],
        [Heading("Not present", 2, "pdf_outline", "high")])
    assert "outline_heading_not_visible_page:2" in extracted.warnings
    assert "semantic_chapters_unverified" in extracted.warnings
    assert all(c["title"] != "Not present" for c in canonical.chapters)


def test_outline_depth_is_preserved_as_provenance():
    _, canonical = _source(["Part I\nFirst.", "Chapter 1\nSecond."],
        [Heading("Part I", 1, "pdf_outline", "high", 0),
         Heading("Chapter 1", 2, "pdf_outline", "high", 2)])
    assert [chapter["locator"].get("hierarchy_level") for chapter in canonical.chapters] == [0, 2]


def test_no_outline_uses_repeated_visible_chapter_pattern_without_size_split():
    text = "Chapter 1\n" + ("A long paragraph. " * 2400)
    extracted, canonical = _source([text, "Chapter 2\nA second chapter."], [])
    assert [c["title"] for c in canonical.chapters] == ["Chapter 1", "Chapter 2"]
    assert canonical.chapters[0]["end"] - canonical.chapters[0]["start"] > 30000
    assert "semantic_chapters_unverified" not in extracted.warnings
    assert len([u for u in canonical.units if u["chapter_id"] == canonical.chapters[0]["id"]]) > 10


def test_text_toc_requires_unique_monotonic_visible_matches():
    pages = ["Contents\nThe Road\nThe Door\nThe Garden",
             "The Road\nFirst section.", "The Door\nSecond section.",
             "The Garden\nThird section."]
    extracted, canonical = _source(pages, [])
    assert [c["title"] for c in canonical.chapters] == [
        "Contents", "The Road", "The Door", "The Garden"]
    assert [c["structure_confidence"] for c in canonical.chapters] == ["medium"] * 4
    assert "semantic_chapters_unverified" not in extracted.warnings


def test_ambiguous_no_outline_stays_unclassified_not_authoritative():
    extracted, canonical = _source(["A beginning.", "A continuation."], [])
    assert len(canonical.chapters) == 1
    assert canonical.chapters[0]["structure_confidence"] == "unverified"
    assert "semantic_chapters_unverified" in extracted.warnings


def test_line_geometry_reconstructs_paragraphs_without_rewriting_words():
    pages = ["Chapter 1\nFirst line\ncontinued line\nSecond paragraph.",
             "Chapter 2\nFinal prose."]
    layout = {1: (pages[0].splitlines(), {1, 3}), 2: (pages[1].splitlines(), {1})}
    _, canonical = _source(pages, [], layout)
    paragraphs = [b for b in canonical.blocks if b["kind"] == "paragraph"]
    assert any("First line\ncontinued line" in canonical.text[b["start"]:b["end"]] for b in paragraphs)
    assert any(canonical.text[b["start"]:b["end"]] == "Second paragraph." for b in paragraphs)
    assert all(canonical.text[b["start"]:b["end"]].strip() for b in paragraphs)


def test_source_ids_are_stable_and_version_changes_when_extraction_changes():
    _, first = _source(["Chapter 1\nSome prose.", "Chapter 2\nMore prose."])
    _, again = _source(["Chapter 1\nSome prose.", "Chapter 2\nMore prose."])
    _, altered = _source(["Chapter 1\nSome changed prose.", "Chapter 2\nMore prose."])
    assert [u["id"] for u in first.units] == [u["id"] for u in again.units]
    assert first.digest != altered.digest
    assert first.chapters[0]["hash"] != altered.chapters[0]["hash"]


def test_private_maurice_exact_reference_if_available():
    root = Path(__file__).resolve().parents[1] / "data" / "local_objects_folioryn_dev"
    matches = list(root.glob("users/*/books/9f5ad32d-2511-4443-9924-eb8d19b9be81/original.pdf"))
    if not matches:
        pytest.skip("Private Maurice original is unavailable on this machine")
    original = matches[0]
    assert hashlib.sha256(original.read_bytes()).hexdigest() == "866ab5208fc68efbbb35d243f48472bf6ccbaa53bc2a81c9d4bc247e76baafff"
    outline, warnings = pdf_outline(original)
    assert not warnings
    assert len(outline) == 12
    assert [item.page for item in outline[1:]] == [5, 8, 13, 17, 21, 24, 28, 33, 39, 44, 50]
    artifacts = sorted((original.parent / "extraction").glob("*/page-*.json"))
    if len(artifacts) != 56:
        pytest.skip("Private page checkpoints are unavailable")
    blocks = [ParsedBlock(**entry) for path in artifacts
              for entry in json.loads(path.read_text(encoding="utf-8"))["blocks"]]
    extracted = structure_pdf(Extraction(blocks, 56, 56,
        pipeline_fingerprint="maurice-test-checkpoints"), outline, pdf_paragraph_breaks(original))
    canonical = build("9f5ad32d-2511-4443-9924-eb8d19b9be81",
        "866ab5208fc68efbbb35d243f48472bf6ccbaa53bc2a81c9d4bc247e76baafff",
        extracted, pipeline_version=STRUCTURE_VERSION)
    assert [item["title"] for item in canonical.chapters if item["role"] == "main"] == [
        item.title for item in outline[1:]]
    assert len(canonical.chapters) == 13
    assert len([b for b in canonical.blocks if b["locator"].get("page") == 56]) > 0
    assert {"cover", "contents", "main", "back_matter", "page_label"}.issubset(
        {b["formatting"].get("role") for b in canonical.blocks})
    assert "cover_ocr_requires_source_review" in extracted.warnings
    assert all(canonical.text[u["start"]:u["end"]].strip() for u in canonical.units)
    assert all(canonical.text[c["start"]:c["end"]].strip() for c in canonical.chunks)


def test_private_alice_recovers_twelve_chapters_without_promoting_source():
    root = Path(__file__).resolve().parents[1] / "data" / "local_objects_folioryn_dev"
    matches = list(root.glob("users/*/books/a99e1376-584e-4c8b-8a7b-2c549145fc37/original.pdf"))
    if not matches:
        pytest.skip("Private Alice original is unavailable")
    original = matches[0]
    assert hashlib.sha256(original.read_bytes()).hexdigest() == "21ccde5fdb5005144124d7c5fd2a5200615b038fba0364ff70831e5794722b60"
    artifacts = sorted(original.parent.glob("extraction/*/page-*.json"))
    if len(artifacts) != 216:
        pytest.skip("Private Alice checkpoints are unavailable")
    blocks = [ParsedBlock(**entry) for path in artifacts
              for entry in json.loads(path.read_text(encoding="utf-8"))["blocks"]]
    extracted = structure_pdf(Extraction(blocks, 216, 216,
        pipeline_fingerprint="alice-structure-regression"), [], pdf_paragraph_breaks(original))
    canonical = build("a99e1376-584e-4c8b-8a7b-2c549145fc37",
        "21ccde5fdb5005144124d7c5fd2a5200615b038fba0364ff70831e5794722b60",
        extracted, pipeline_version=STRUCTURE_VERSION)
    main = [chapter for chapter in canonical.chapters if chapter["role"] == "main"]
    assert len(main) == 12
    assert [chapter["locator"]["page"] for chapter in main] == [
        19, 33, 47, 59, 76, 92, 111, 128, 146, 163, 178, 192]
    assert all(chapter["structure_confidence"] == "medium" for chapter in main)
    assert len({chapter["title"] for chapter in main}) == 12


def test_private_alice_page_73_does_not_append_reversed_ocr_to_prose():
    from app.services.ocr_pdf import extract_page, open_documents
    root = Path(__file__).resolve().parents[1] / "data" / "local_objects_folioryn_dev"
    matches = list(root.glob("users/*/books/a99e1376-584e-4c8b-8a7b-2c549145fc37/original.pdf"))
    if not matches:
        pytest.skip("Private Alice original is unavailable")
    original = matches[0]
    assert hashlib.sha256(original.read_bytes()).hexdigest() == "21ccde5fdb5005144124d7c5fd2a5200615b038fba0364ff70831e5794722b60"
    native, rendered = open_documents(original)
    try:
        page = native.pages[72]
        result = extract_page(page, rendered, 73, "eng")
        page.close()
    finally:
        native.close()
        rendered.close()
    assert result.needs_review
    assert len(result.blocks) == 1
    assert result.blocks[0].locator["extraction_method"] == "native"
    assert "a great thistle" in result.blocks[0].text
    assert any(candidate["engine"] == "tesseract" for candidate in result.candidates)
    assert "overlapping_text_candidate_selected_page:73" in result.warnings


def test_private_alice_nontext_review_eligibility():
    from app.models import ExtractionPage
    from app.routers.ingestion import _nontext_eligible
    from app.services.ocr_pdf import extract_page, open_documents
    root = Path(__file__).resolve().parents[1] / "data" / "local_objects_folioryn_dev"
    matches = list(root.glob("users/*/books/a99e1376-584e-4c8b-8a7b-2c549145fc37/original.pdf"))
    if not matches:
        pytest.skip("Private Alice original is unavailable")
    original = matches[0]
    assert hashlib.sha256(original.read_bytes()).hexdigest() == "21ccde5fdb5005144124d7c5fd2a5200615b038fba0364ff70831e5794722b60"
    native, rendered = open_documents(original)
    try:
        for number, eligible in [(1, False), (5, False), (10, True),
                                 (73, False), (214, True), (215, True), (216, True)]:
            page = native.pages[number - 1]
            result = extract_page(page, rendered, number, "eng")
            page.close()
            checkpoint = ExtractionPage(page_number=number, method=result.method,
                confidence=round(result.confidence) if result.confidence is not None else None,
                needs_review=int(result.needs_review), artifact_key="private",
                artifact_sha256="a" * 64, run_id="test")
            artifact = {"blocks": [{"text": block.text} for block in result.blocks],
                        "candidates": result.candidates}
            assert _nontext_eligible(checkpoint, artifact, 216) is eligible
    finally:
        native.close()
        rendered.close()


def test_structure_pdf_strips_running_headers_and_footers_while_keeping_chapters():
    raw = Extraction(
        blocks=[
            ParsedBlock("Annotated by Purple Culture\nChapter 1\nMara opened the door.\nPage 1", "paragraph", {"format": "pdf", "page": 1}),
            ParsedBlock("Annotated by Purple Culture\nShe looked out at the snow.\nPage 2", "paragraph", {"format": "pdf", "page": 2}),
            ParsedBlock("Annotated by Purple Culture\nChapter 2\nIlya arrived at dusk.\nPage 3", "paragraph", {"format": "pdf", "page": 3}),
        ],
        expected_sections=3,
        processed_sections=3,
        warnings=[],
        needs_review=False,
    )
    structured = structure_pdf(raw, [])
    body_text = "\n".join(b.text for b in structured.blocks if b.formatting.get("translate_default", True))
    assert "Annotated by Purple Culture" not in body_text
    assert "Page 1" not in body_text
    assert "Page 2" not in body_text
    assert "Page 3" not in body_text
    assert "Chapter 1" in body_text
    assert "Chapter 2" in body_text
    assert "Mara opened the door." in body_text
    assert "Ilya arrived at dusk." in body_text
