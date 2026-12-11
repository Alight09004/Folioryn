"""Conservative, source-preserving PDF structure from page checkpoints.

An outline is evidence of a section only when its destination and visible
heading agree. Technical translation windows are never called chapters.
"""

from collections import Counter
import re
import statistics
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

import pypdfium2 as pdfium
import pdfplumber

from app.services.parsers.base import Extraction, ParsedBlock

STRUCTURE_VERSION = "d1-structure-v3"

_CHAPTER_GUARD_RE = re.compile(
    r"^(?:chapter|part|book|chương|phần)\s+(?:\d+|[IVXLC]+)\b"
    r"|^第[一二三四五六七八九十百千0-9０-９]+[章話節回巻部編]"
    r"|^제\s*\d+\s*[장화편부]",
    re.I,
)
_FOOTER_PAGE_NUM_RE = re.compile(
    r"^(?:[-—–•]\s*)?(?:(?:page|trang|p\.?)\s*)?\d{1,4}(?:\s*/\s*\d{1,4})?(?:\s*[-—–•])?$"
    r"|^第\s*\d{1,4}\s*[页頁]$",
    re.I,
)


def _running_template(line: str) -> str:
    return re.sub(r"\d+", "#", " ".join(line.split())).lower()


def _fold(value: str) -> str:
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", value).casefold()))


@dataclass(frozen=True)
class Heading:
    title: str
    page: int
    source: str
    confidence: str
    level: int = 0


def pdf_outline(path) -> tuple[list[Heading], list[str]]:
    """Return only validated, ordered outline entries; never trust bookmarks alone."""
    warnings: list[str] = []
    headings: list[Heading] = []
    document = pdfium.PdfDocument(str(path))
    try:
        entries = list(document.get_toc())
        if len(entries) > 2000:
            return [], ["outline_too_large"]
        prior_page = 0
        seen: set[tuple[int, str]] = set()
        for entry in entries:
            destination = entry.get_dest()
            if destination is None:
                warnings.append("outline_destination_missing")
                continue
            page = destination.get_index() + 1
            title = " ".join(entry.get_title().split())[:255]
            key = (page, _fold(title))
            if not title or page < 1 or page > len(document) or key in seen or page < prior_page:
                warnings.append("outline_entry_unreliable")
                continue
            seen.add(key)
            prior_page = page
            level = getattr(entry, "level", 0)
            if not isinstance(level, int) or not 0 <= level <= 12:
                warnings.append("outline_level_unreliable")
                level = 0
            headings.append(Heading(title, page, "pdf_outline", "high", level))
    finally:
        document.close()
    return headings, warnings


def _heading_line(lines: list[str], title: str) -> int | None:
    wanted = _fold(title)
    for index, line in enumerate(lines):
        if _fold(line) == wanted:
            return index
    chapter = re.match(r"chapter\s+([ivxlc\d]+)", wanted, re.I)
    if chapter:
        for index, line in enumerate(lines[:12]):
            joined = _fold(" ".join(lines[index:index + 2]))
            if joined.startswith("chapter " + chapter.group(1)):
                return index
    return None


def _chapter_on_page(lines: list[str]) -> tuple[str, str, int] | None:
    """Return visible chapter number, following title and line index."""
    for index, line in enumerate(lines[:10]):
        one = _fold(line)
        two = _fold(" ".join(lines[index:index + 2]))
        match = re.match(r"chapter\s+([ivxlc]+|\d+)\b", two, re.I)
        if not match or (one != "chapter" and not one.startswith("chapter ")):
            continue
        title_index = index + (2 if one == "chapter" else 1)
        return match.group(1).upper(), _fold(lines[title_index]) if title_index < len(lines) else "", index
    return None


def _chapter_heading_span(lines: list[str], index: int) -> int:
    found = _chapter_on_page(lines[index:index + 3])
    if not found or found[2] != 0:
        return 1
    span = 3 if _fold(lines[index]) == "chapter" else 2
    title = lines[index + span - 1].strip() if index + span <= len(lines) else ""
    if not title or len(title) > 100 or not any(ch.isalpha() for ch in title):
        return 1
    return span if title.upper() == title else 1


def pdf_paragraph_breaks(path) -> dict[int, tuple[list[str], set[int]]]:
    """Geometry hints only; original checkpoint line text is the authority."""
    result = {}
    with pdfplumber.open(path) as document:
        for page_number, page in enumerate(document.pages, 1):
            lines = page.extract_text_lines(layout=False, strip=True)
            if len(lines) > 20000:
                continue
            gaps = [float(lines[i]["top"]) - float(lines[i - 1]["bottom"])
                    for i in range(1, len(lines))]
            ordinary = [gap for gap in gaps if 0 <= gap < 5]
            baseline = statistics.median(ordinary) if ordinary else 2.0
            breaks = {i for i, gap in enumerate(gaps, 1) if gap > baseline + 3.5}
            result[page_number] = ([item["text"] for item in lines], breaks)
            page.close()
    return result


def pdf_metadata(path) -> tuple[str | None, str | None]:
    """Embedded claims, not a transcript; reject control-heavy or empty values."""
    with pdfplumber.open(path) as document:
        metadata = document.metadata or {}
    def clean(value):
        if not isinstance(value, str):
            return None
        value = " ".join(value.split())
        if not 2 <= len(value) <= 255 or any(ord(ch) < 32 for ch in value):
            return None
        return value
    return clean(metadata.get("Title")), clean(metadata.get("Author"))


def structure_pdf(extracted: Extraction, outline: list[Heading],
                  layout: dict[int, tuple[list[str], set[int]]] | None = None,
                  layout_headings: list[Heading] | None = None) -> Extraction:
    """Refine page blocks without discarding a character of checkpoint text.

    Only exact visible headings become boundaries. OCR pages are left intact;
    their text is evidence to review, not silently corrected from metadata.
    """
    by_page: dict[int, list[Heading]] = {}
    for item in outline:
        by_page.setdefault(item.page, []).append(item)
    if not outline:
        # Prefer native text when several image XObjects repeat the same OCR.
        pages: dict[int, list[str]] = {}
        for block in extracted.blocks:
            page = block.locator.get("page")
            if isinstance(page, int) and (page not in pages or
                block.locator.get("extraction_method") == "native"):
                pages[page] = block.text.splitlines()
        for toc_page, toc_lines in pages.items():
            toc_index = next((i for i, line in enumerate(toc_lines[:4])
                if _fold(line).rstrip(" ") in {"contents", "table of contents"}), None)
            if toc_index is None:
                continue
            candidates = [line.strip() for line in toc_lines[toc_index + 1:80]
                if 2 <= len(line.strip()) <= 100]
            resolved = []
            for title in candidates:
                destinations = [page for page, lines in pages.items() if page > toc_page
                    and _heading_line(lines[:10], title) is not None]
                if len(destinations) == 1:
                    resolved.append(Heading(title, destinations[0], "matched_toc", "medium"))
            # Historical tables often have a printed page number above CONTENTS,
            # noisy page-number columns and Roman-numeral entries. Match each
            # numbered entry to one visible body heading, including split lines.
            entries = []
            for line in candidates:
                match = re.match(r"^([IVXLC]+)\.?\s+(.+)", line, re.I)
                if match:
                    title = re.sub(r"(?:\s+\d+|\s+\w{1,3}|\s+\.{2,}\s*\d+)$", "", match.group(2)).strip()
                    entries.append(_fold(title))
            body = [(page, found) for page, lines in pages.items() if page > toc_page
                    and (found := _chapter_on_page(lines))]
            body.sort(key=lambda item: item[0])
            if len(entries) >= 3 and len(body) == len(entries):
                similarities = [SequenceMatcher(None, expected, found[1], autojunk=False).ratio()
                    for expected, (_, found) in zip(entries, body)]
                if all(score >= 0.55 for score in similarities):
                    resolved = [Heading("CHAPTER " + found[0] + ".", page,
                        "matched_toc", "medium") for page, found in body]
            if len(resolved) >= 3 and [item.page for item in resolved] == sorted(set(item.page for item in resolved)):
                by_page[toc_page] = [Heading(toc_lines[toc_index].strip(), toc_page, "matched_toc", "medium")]
                for item in resolved:
                    by_page.setdefault(item.page, []).append(item)
                break
        inferred = []
        heading_pattern = re.compile(
            r"^(?:"
            r"(?:chapter|part|book|chương|phần)\s+(?:\d+|[IVXLC]+)\b.{0,100}"
            r"|第[一二三四五六七八九十百千0-9０-９]+[章話節回巻部編].{0,80}"
            r"|(?:序章|終章|プロローグ|エピローグ).{0,60}"
            r"|제\s*\d+\s*[장화편부].{0,80}"
            r"|(?:프롤로그|에필로그).{0,60}"
            r")$",
            re.I,
        )
        for block in extracted.blocks:
            page = block.locator.get("page")
            if isinstance(page, int):
                for line in block.text.splitlines()[:8]:
                    if heading_pattern.fullmatch(line.strip()):
                        inferred.append(Heading(line.strip(), page, "visible_heading", "medium"))
        if len(inferred) >= 2 and not any(by_page.values()):
            for item in inferred:
                by_page.setdefault(item.page, []).append(item)
    for item in layout_headings or []:
        if not by_page.get(item.page) and _CHAPTER_GUARD_RE.match(item.title):
            by_page[item.page] = [item]
    warnings = list(extracted.warnings)
    blocks: list[ParsedBlock] = []
    page_blocks = [b for b in extracted.blocks if isinstance(b.locator.get("page"), int)]
    page_count = len({b.locator.get("page") for b in page_blocks})
    repeat_threshold = 2 if page_count in (2, 3) else max(2, page_count // 3)
    top_counter = Counter(
        _running_template(b.text.splitlines()[0])
        for b in page_blocks
        if b.text.splitlines() and len(b.text.splitlines()[0].strip()) <= 100
    )
    bottom_counter = Counter(
        _running_template(b.text.splitlines()[-1])
        for b in page_blocks
        if b.text.splitlines() and len(b.text.splitlines()[-1].strip()) <= 100
    )
    main_seen = False
    back_seen = False
    printed_offset: int | None = None
    seen_heading_pages: set[tuple[int, str]] = set()
    for original in extracted.blocks:
        page = original.locator.get("page")
        if not isinstance(page, int):
            blocks.append(original)
            continue
        lines = original.text.splitlines()
        if not lines:
            continue
        page_layout = (layout or {}).get(page)
        breaks = page_layout[1] if page_layout and page_layout[0] == lines else set()
        if page_layout and page_layout[0] != lines and original.locator.get("extraction_method") == "native":
            warnings.append(f"paragraph_geometry_unverified_page:{page}")
        def add_paragraphs(start: int, end: int, role: str):
            cuts = [start] + sorted(i for i in breaks if start < i < end) + [end]
            for left, right in zip(cuts, cuts[1:]):
                text = "\n".join(lines[left:right]).strip()
                if text:
                    blocks.append(ParsedBlock(text, "paragraph", dict(original.locator),
                        {"role": role, "translate_default": role in {"main", "unclassified"},
                         "paragraph_evidence": "line_geometry" if breaks else "page_text"}))
        boundaries: dict[int, Heading] = {}
        for heading in by_page.get(page, []):
            heading_key = (page, _fold(heading.title))
            if heading_key in seen_heading_pages:
                continue
            match = _heading_line(lines, heading.title)
            if match is None:
                # The same physical page may contain multiple OCR/native blocks;
                # a later block can still contain the verified heading.
                continue
            elif match in boundaries:
                warnings.append(f"outline_heading_ambiguous_page:{page}")
            else:
                boundaries[match] = heading
                seen_heading_pages.add(heading_key)
        # A single linked contents page is distinguishable from prose when
        # most outline titles occur as consecutive standalone lines.
        effective_headings = [heading for items in by_page.values() for heading in items]
        toc_titles = {_fold(h.title) for h in effective_headings if _fold(h.title) != "contents"}
        is_toc = len(toc_titles) >= 3 and sum(_fold(line) in toc_titles for line in lines) >= min(3, len(toc_titles))
        first_main_page = min((item.page for item in effective_headings if _fold(item.title) != "contents"), default=1)
        cover_evidence = (page == 1 and first_main_page > 1 and
                          original.locator.get("extraction_method") == "ocr")
        page_role = (
            "contents" if is_toc
            else "cover" if cover_evidence
            else "main" if main_seen
            else "front_matter" if (effective_headings and page < first_main_page)
            else "unclassified"
        )
        if page_role == "main" and back_seen:
            page_role = "back_matter"
        first = 0
        end_limit = len(lines)
        if len(lines) > 1:
            top_line = lines[0].strip()
            if top_line and not _CHAPTER_GUARD_RE.match(top_line) and not (0 in boundaries):
                if top_line.isdigit():
                    number = int(top_line)
                    offset = page - number
                    if printed_offset is None:
                        printed_offset = offset
                    if offset == printed_offset:
                        blocks.append(ParsedBlock(lines[0], "page_label", {**original.locator,
                            "printed_page_label": top_line}, {"role": "page_label", "translate_default": False}))
                        first = 1
                    else:
                        warnings.append(f"printed_page_label_unverified_page:{page}")
                elif len(top_line) <= 100 and page_count >= 2 and top_counter[_running_template(top_line)] >= repeat_threshold:
                    warnings.append(f"repeated_running_header_page:{page}")
                    first = 1
            if end_limit - first > 1:
                bot_line = lines[-1].strip()
                if bot_line and not _CHAPTER_GUARD_RE.match(bot_line) and not ((end_limit - 1) in boundaries):
                    if _FOOTER_PAGE_NUM_RE.match(bot_line) or (
                        len(bot_line) <= 100 and page_count >= 2 and bottom_counter[_running_template(bot_line)] >= repeat_threshold
                    ):
                        warnings.append(f"repeated_running_footer_page:{page}")
                        end_limit -= 1
        cursor = first
        for index in sorted(boundaries):
            if index < cursor or index >= end_limit:
                continue
            if index > cursor:
                role = "back_matter" if back_seen else page_role
                add_paragraphs(cursor, index, role)
            heading = boundaries[index]
            if _fold(heading.title) not in {"contents"}:
                main_seen = True
                page_role = "main"
            role = "contents" if _fold(heading.title) == "contents" else "main"
            span = _chapter_heading_span(lines, index) if _fold(heading.title).startswith("chapter ") else 1
            blocks.append(ParsedBlock("\n".join(lines[index:index + span]), "heading", dict(original.locator),
                {"role": role, "evidence": heading.source,
                 "hierarchy_level": heading.level,
                 "structure_confidence": heading.confidence,
                 "translate_default": role == "main"}))
            cursor = index + span
        if cursor < end_limit:
            tail = lines[cursor:end_limit]
            # An explicit end marker followed by publisher language is strong
            # evidence of back matter, even when both share a physical page.
            marker = next((i for i, line in enumerate(tail) if _fold(line) == "the end"), None)
            groups = [(cursor, end_limit, page_role)] if marker is None else [
                (cursor, cursor + marker + 1, page_role),
                (cursor + marker + 1, end_limit, "back_matter")]
            if marker is not None:
                back_seen = True
            for left, right, role in groups:
                add_paragraphs(left, right, role)
    for page, headings in by_page.items():
        for heading in headings:
            if (page, _fold(heading.title)) not in seen_heading_pages:
                warnings.append(f"outline_heading_not_visible_page:{page}")
    # No heading evidence: preserve a single unclassified logical section.
    if not any(block.kind == "heading" and block.formatting.get("role") == "main" for block in blocks):
        warnings.append("semantic_chapters_unverified")
    if any(block.formatting.get("role") == "cover" and
           block.locator.get("extraction_method") == "ocr" for block in blocks):
        warnings.append("cover_ocr_requires_source_review")
    return Extraction(blocks, extracted.expected_sections, extracted.processed_sections,
                      warnings, extracted.needs_review, extracted.language,
                      extracted.pipeline_fingerprint)
