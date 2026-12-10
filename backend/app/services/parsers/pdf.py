"""Text-PDF extraction with page anchors and conservative layout warnings."""

from collections import Counter
from pathlib import Path
import os
import re
import time

import pdfplumber

from .base import Extraction, ExtractionError, ParsedBlock


_HYPHEN_END_RE = re.compile(r"([A-Za-zÀ-ỹ]{2,})-$")
_LOWER_WORD_START_RE = re.compile(r"^[a-zà-ỹ]{2,}")
_CJK_SPACE_RE = re.compile(r"([\u4e00-\u9fff\u3400-\u4dbf\u3040-\u30ff\u3000-\u303f\uff00-\uffef])\s+([\u4e00-\u9fff\u3400-\u4dbf\u3040-\u30ff\u3000-\u303f\uff00-\uffef])")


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


def _is_cjk_dominant(text: str) -> bool:
    cjk = sum(1 for ch in text if 0x4E00 <= ord(ch) <= 0x9FFF or 0x3040 <= ord(ch) <= 0x30FF or 0xAC00 <= ord(ch) <= 0xD7AF)
    latin = sum(1 for ch in text if ("A" <= ch <= "Z") or ("a" <= ch <= "z") or (0x00C0 <= ord(ch) <= 0x024F))
    return cjk >= 2 and cjk >= latin


def _join_line_words(line_words: list[tuple[str, float, float]]) -> str:
    """Join words in a visual line, reconstructing letter-spaced headings and collapsing intra-CJK gaps."""
    if not line_words:
        return ""
    texts = [w[0] for w in line_words]
    if len(texts) >= 4 and sum(len(t) == 1 for t in texts) >= len(texts) * 0.75:
        gaps = [max(0.0, line_words[i][1] - line_words[i - 1][2]) for i in range(1, len(line_words))]
        small_gaps = [g for g in gaps if g <= 9.0]
        if small_gaps:
            threshold = max(small_gaps) * 1.35 + 1.0
            out = [texts[0]]
            for i in range(1, len(texts)):
                gap = gaps[i - 1]
                if gap > threshold:
                    out.append(" ")
                out.append(texts[i])
            joined = "".join(out)
            return _CJK_SPACE_RE.sub(r"\1\2", _CJK_SPACE_RE.sub(r"\1\2", joined))
    joined = " ".join(texts)
    if _is_cjk_dominant(joined):
        joined = _CJK_SPACE_RE.sub(r"\1\2", _CJK_SPACE_RE.sub(r"\1\2", joined))
    return joined


def _join_paragraph_lines(lines: list[str]) -> str:
    """Join wrapped visual lines into a paragraph, preserving line breaks between Pinyin and CJK lines."""
    if not lines:
        return ""
    merged = lines[0].strip()
    prev_cjk = _is_cjk_dominant(merged)
    for raw_line in lines[1:]:
        nxt = raw_line.strip()
        if not nxt:
            continue
        nxt_cjk = _is_cjk_dominant(nxt)
        if prev_cjk != nxt_cjk:
            merged = f"{merged}\n{nxt}"
        elif _HYPHEN_END_RE.search(merged) and _LOWER_WORD_START_RE.match(nxt):
            merged = merged[:-1] + nxt
        elif prev_cjk and nxt_cjk:
            merged = f"{merged}{nxt}"
        else:
            merged = f"{merged} {nxt}"
        prev_cjk = nxt_cjk
    return merged.strip()


def _image_coverage(page) -> float | None:
    """Conservative geometry signal, not an OCR or text-presence test."""
    images = page.images
    if not images:
        return 0.0
    width, height = float(getattr(page, "width", 0)), float(getattr(page, "height", 0))
    if width <= 0 or height <= 0:
        return None
    covered = 0.0
    for image in images:
        try:
            x0, x1 = float(image["x0"]), float(image["x1"])
            top = float(image.get("top", image.get("y0")))
            bottom = float(image.get("bottom", image.get("y1")))
        except (KeyError, TypeError, ValueError):
            return None
        left, right = max(0, x0), min(width, x1)
        upper, lower = max(0, top), min(height, bottom)
        covered += max(0, right - left) * max(0, lower - upper)
    # Overlapping images can overcount. This remains a review signal only.
    return min(1.0, covered / (width * height))


def extract(path: Path, max_pages: int = 1000, progress=None) -> Extraction:
    deadline = time.monotonic() + int(os.getenv("D1_MAX_STAGE_SECONDS", "3600"))
    try:
        pdf = pdfplumber.open(path)
    except Exception as exc:
        code = "encrypted_document" if "password" in str(exc).lower() else "invalid_pdf"
        raise ExtractionError(code, "PDF cannot be opened without unsupported processing") from exc
    blocks = []
    warnings = []
    scanned = 0
    uncertain = False
    total_words = 0
    page_lines = []
    try:
        if len(pdf.pages) > max_pages:
            raise ExtractionError("resource_limit", "PDF has too many pages")
        for page_number, page in enumerate(pdf.pages, 1):
            if time.monotonic() > deadline:
                raise ExtractionError("resource_limit", "PDF processing time limit exceeded")
            try:
                words = page.extract_words(x_tolerance=2, y_tolerance=3)
                total_words += len(words)
                if len(words) > 20000 or total_words > int(os.getenv("D1_MAX_PDF_WORDS", "1000000")):
                    raise ExtractionError("resource_limit", "PDF page has excessive text geometry")
                if not words:
                    if page.images:
                        scanned += 1
                        warnings.append(f"ocr_required_page:{page_number}")
                    else:
                        warnings.append(f"blank_page:{page_number}")
                    page_lines.append([])
                    continue
                coverage = _image_coverage(page)
                if page.images:
                    if coverage is None:
                        warnings.append(f"image_extent_unknown_page:{page_number}")
                        uncertain = True
                    elif coverage >= 0.75 and len(words) <= 30:
                        scanned += 1
                        warnings.append(f"mixed_ocr_required_page:{page_number}")
                    elif coverage >= 0.50 or (coverage >= 0.25 and len(words) <= 80):
                        warnings.append(f"mixed_image_text_review_page:{page_number}")
                        uncertain = True
                mid = page.width / 2
                left = [w for w in words if float(w["x1"]) < mid - 15]
                right = [w for w in words if float(w["x0"]) > mid + 15]
                center = [w for w in words if float(w["x0"]) <= mid + 15 and float(w["x1"]) >= mid - 15]
                columns = bool(left and right and min(len(left), len(right)) > len(words) * 0.2
                               and len(center) < len(words) * 0.03)
                if columns:
                    warnings.append(f"two_column_layout_page:{page_number}")
                    ordered = [(w, 0) for w in sorted(left, key=lambda w: (round(float(w["top"]) / 4), float(w["x0"])))]
                    ordered += [(w, 1) for w in sorted(right, key=lambda w: (round(float(w["top"]) / 4), float(w["x0"])))]
                    if len(ordered) < len(words) * 0.95:
                        warnings.append(f"ambiguous_reading_order_page:{page_number}")
                else:
                    ordered = [(w, 0) for w in sorted(words, key=lambda w: (round(float(w["top"]) / 4), float(w["x0"])))]
                # Group visual lines, then join contiguous lines into paragraphs.
                lines = []
                for word, column in ordered:
                    top = float(word["top"])
                    w_tuple = (word["text"], float(word["x0"]), float(word["x1"]))
                    if not lines or abs(top - lines[-1][0]) > 3 or column != lines[-1][4]:
                        lines.append([top, [w_tuple], float(word["x0"]), float(word["bottom"]), column])
                    else:
                        lines[-1][1].append(w_tuple)
                        lines[-1][3] = max(lines[-1][3], float(word["bottom"]))
                page_lines.append([(top, _join_line_words(words_in_line), x0, bottom, col) for top, words_in_line, x0, bottom, col in lines])
            finally:
                page.close()
            if progress and (page_number % 10 == 0 or page_number == len(pdf.pages)):
                progress(page_number, len(pdf.pages))
        if scanned:
            raise ExtractionError("ocr_required", "PDF contains image-only pages requiring OCR")
        top_counter = Counter(_running_template(lines[0][1]) for lines in page_lines if lines and len(lines[0][1].strip()) <= 100)
        bottom_counter = Counter(_running_template(lines[-1][1]) for lines in page_lines if lines and len(lines[-1][1].strip()) <= 100)
        repeat_threshold = 2 if len(page_lines) in (2, 3) else (max(2, len(page_lines) // 3) if len(page_lines) >= 4 else 2)
        for page_number, lines in enumerate(page_lines, 1):
            paragraph = []
            last_bottom = None
            last_column = None
            def flush():
                if paragraph:
                    text = _join_paragraph_lines([item[1] for item in paragraph])
                    if text:
                        blocks.append(ParsedBlock(text, "paragraph",
                            {"format": "pdf", "page": page_number,
                             "bbox": [paragraph[0][2], paragraph[0][0], paragraph[-1][2], paragraph[-1][3]]}))
                    paragraph.clear()
            for line_number, line in enumerate(lines):
                top, text, x0, bottom, column = line
                cleaned = text.strip()
                tmpl = _running_template(cleaned)
                is_header = (line_number == 0 and len(lines) > 1 and not _CHAPTER_GUARD_RE.match(cleaned)
                             and len(cleaned) <= 100 and len(page_lines) >= 2 and top_counter[tmpl] >= repeat_threshold)
                is_footer = (line_number == len(lines) - 1 and len(lines) > 1 and not _CHAPTER_GUARD_RE.match(cleaned)
                             and (_FOOTER_PAGE_NUM_RE.match(cleaned) or (len(cleaned) <= 100 and len(page_lines) >= 2 and bottom_counter[tmpl] >= repeat_threshold)))
                if is_header or is_footer:
                    flush()
                    warnings.append(f"repeated_running_text_page:{page_number}")
                    continue
                if last_bottom is not None and (top - last_bottom > 12 or column != last_column):
                    flush()
                paragraph.append(line)
                last_bottom = bottom
                last_column = column
            flush()
        if not blocks:
            raise ExtractionError("empty_document", "PDF has no extractable text")
        severe = uncertain or any(w.startswith("ambiguous_reading_order") for w in warnings)
        return Extraction(blocks, len(pdf.pages), len(page_lines), warnings, severe)
    finally:
        pdf.close()
