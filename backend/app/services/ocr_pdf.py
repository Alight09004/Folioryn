"""Bounded, page-aware PDF extraction. OCR is never a substitute for source review."""

import csv
import io
import os
import subprocess
import tempfile
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import pdfplumber
import pypdfium2 as pdfium

from app.services.parsers.base import ExtractionError, ParsedBlock
from app.services.parsers.pdf import _image_coverage
from app.services.source_language import script_profile
from app.services.document_quality import assess_text, english_function_word_ratio, repeated_candidate


@lru_cache(maxsize=4)
def available_ocr_languages(executable: str | None = None) -> set[str]:
    """Return the set of Tesseract language packs installed in the current runtime."""
    exe = executable or os.getenv("OCR_TESSERACT_EXE", "tesseract")
    tessdata = os.getenv("OCR_TESSDATA_DIR")
    args = [exe, "--list-langs"]
    if tessdata:
        args.extend(["--tessdata-dir", tessdata])
    child_env = {"PATH": os.getenv("PATH", ""), "LC_ALL": os.getenv("LC_ALL", "C.UTF-8")}
    if tessdata:
        child_env["TESSDATA_PREFIX"] = tessdata
    elif os.getenv("TESSDATA_PREFIX"):
        child_env["TESSDATA_PREFIX"] = os.environ["TESSDATA_PREFIX"]
    try:
        proc = subprocess.run(args, capture_output=True, text=True, env=child_env, timeout=10, check=False)
        if proc.returncode != 0:
            return set()
        lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        return {line for line in lines if not line.startswith("List of available languages")}
    except OSError:
        return set()


@lru_cache(maxsize=4)
def tesseract_version(executable: str | None = None) -> str:
    exe = executable or os.getenv("OCR_TESSERACT_EXE", "tesseract")
    try:
        proc = subprocess.run([exe, "--version"], capture_output=True, text=True,
            env={"PATH": os.getenv("PATH", "")}, timeout=5, check=False)
        if proc.returncode == 0:
            return (proc.stdout or proc.stderr).splitlines()[0][:80]
    except (OSError, subprocess.TimeoutExpired, IndexError):
        pass
    return "unavailable"


_CJK_OCR_PACKS = {
    "jpn", "jpn_vert", "kor", "kor_vert",
    "chi_sim", "chi_sim_vert", "chi_tra", "chi_tra_vert",
}


def ensure_ocr_languages_available(language_spec: str) -> None:
    """Fail safely when a required CJK OCR pack is missing instead of falling back to eng."""
    requested = [part.strip() for part in language_spec.split("+") if part.strip()]
    if not requested or not any(lang in _CJK_OCR_PACKS for lang in requested):
        return
    installed = available_ocr_languages()
    if not installed:
        return
    missing = [lang for lang in requested if lang not in installed and lang != "eng"]
    if missing:
        raise ExtractionError(
            "ocr_language_unavailable",
            f"Required OCR language pack(s) unavailable: {', '.join(missing)}",
        )


def probe_image_script(image) -> str | None:
    """Bounded script probe on a downscaled crop for image-only PDFs with unknown language."""
    installed = available_ocr_languages()
    cjk_packs = [p for p in ("jpn", "kor", "chi_sim", "chi_tra") if p in installed]
    if not cjk_packs:
        return None
    probe_spec = "+".join(["eng"] + cjk_packs[:3])
    sample = image.copy()
    sample.thumbnail((1000, 1200))
    try:
        text, _ = _ocr(sample, probe_spec)
    except ExtractionError:
        return None
    finally:
        sample.close()
    sp = script_profile(text)
    if sp["kana"] >= 3:
        return "ja"
    if sp["hangul"] >= 5 and sp["kana"] == 0:
        return "ko"
    if sp["han"] >= 10:
        return "zh"
    return None


@dataclass
class PageResult:
    blocks: list[ParsedBlock]
    method: str
    confidence: float | None
    warnings: list[str]
    needs_review: bool = False
    candidates: list[dict] = field(default_factory=list)


def _candidate(engine: str, text: str, confidence: float | None = None,
               bbox: tuple[float, float, float, float] | None = None) -> dict:
    quality = assess_text(text, confidence)
    version = pdfplumber.__version__ if engine == "native" else tesseract_version()
    return {"engine": engine, "engine_version": version,
            "text": text, "confidence": confidence,
            "bbox": list(bbox) if bbox else None, "quality_score": quality.score,
            "quality_signals": {"replacement_ratio": quality.replacement_ratio,
                "alphabetic_ratio": quality.alphabetic_ratio,
                "suspicious_token_ratio": quality.suspicious_token_ratio}}


def _scan_layout_warnings(image, page_number: int) -> list[str]:
    """Flag obvious scan geometry risks; this cannot prove reading order."""
    gray = image.convert("L")
    gray.thumbnail((480, 640))
    binary = gray.point(lambda value: 0 if value < 160 else 255)
    width, height = binary.size
    if width < 100 or height < 100:
        return []
    data = binary.tobytes()
    columns = [data[x::width].count(0) for x in range(width)]
    left = sum(columns[:width // 3])
    right = sum(columns[width * 2 // 3:])
    center = columns[width * 2 // 5:width * 3 // 5]
    gutter = bool(left > 100 and right > 100 and center and
                  sum(value <= 1 for value in center) >= len(center) * 0.6)
    warnings = [f"multi_column_scan_review_page:{page_number}"] if gutter else []
    if sum(columns) < 100:
        return warnings
    def line_score(picture):
        pixels = picture.tobytes()
        return sum(pixels[row * width:(row + 1) * width].count(0) ** 2
                   for row in range(height))
    baseline = line_score(binary)
    scores = [(line_score(binary.rotate(angle, fillcolor=255)), angle)
              for angle in (-8, -6, -4, -2, 2, 4, 6, 8)]
    best, angle = max(scores)
    if abs(angle) >= 4 and best > baseline * 1.3:
        warnings.append(f"skewed_scan_review_page:{page_number}")
    return warnings


def _dark_pixel_fraction(image) -> float:
    """Conservative blank-page hint from a small scan preview."""
    preview = image.convert("L")
    preview.thumbnail((240, 320))
    values = preview.tobytes()
    return sum(value < 120 for value in values) / max(1, len(values))


def _ocr(image, language: str) -> tuple[str, float | None]:
    ensure_ocr_languages_available(language)
    executable = os.getenv("OCR_TESSERACT_EXE", "tesseract")
    tessdata = os.getenv("OCR_TESSDATA_DIR")
    args = [executable, "stdin", "stdout"]
    if tessdata:
        args.extend(["--tessdata-dir", tessdata])
    # PSM 1 enables orientation detection for rotated scanned pages.
    args.extend(["-l", language, "--oem", "1", "--psm", "1", "tsv"])
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    if stream.tell() > int(os.getenv("OCR_MAX_IMAGE_BYTES", str(24 * 1024 * 1024))):
        raise ExtractionError("resource_limit", "Rendered OCR page exceeds the image budget")
    # A malformed page can generate a large TSV. Keep it off the Python heap,
    # inside the private ingestion temp directory, and inspect size before read.
    private_temp = Path(__file__).resolve().parents[2] / "data" / "ingestion_tmp"
    private_temp.mkdir(parents=True, exist_ok=True)
    # Strip application secrets (DB/R2/Qdrant/Gemini) from the untrusted OCR child env.
    child_env = {
        "PATH": os.getenv("PATH", ""),
        "OMP_THREAD_LIMIT": "1",
        "LC_ALL": os.getenv("LC_ALL", "C.UTF-8"),
    }
    if tessdata:
        child_env["TESSDATA_PREFIX"] = tessdata
    elif os.getenv("TESSDATA_PREFIX"):
        child_env["TESSDATA_PREFIX"] = os.environ["TESSDATA_PREFIX"]
    with tempfile.TemporaryFile(dir=private_temp) as output:
        try:
            result = subprocess.run(args, input=stream.getvalue(), stdout=output,
                                    stderr=subprocess.DEVNULL, shell=False, check=False,
                                    env=child_env,
                                    timeout=int(os.getenv("OCR_PAGE_TIMEOUT_SECONDS", "90")))
        except subprocess.TimeoutExpired as exc:
            raise ExtractionError("ocr_timeout", "OCR page exceeded its time limit") from exc
        except OSError as exc:
            raise ExtractionError("ocr_unavailable", "Local OCR executable is unavailable") from exc
        if result.returncode:
            raise ExtractionError("ocr_failed", "Local OCR could not read a page")
        if output.tell() > 16 * 1024 * 1024:
            raise ExtractionError("resource_limit", "OCR output exceeded the page budget")
        output.seek(0)
        transcription = output.read().decode("utf-8-sig", errors="replace")
    rows = csv.DictReader(io.StringIO(transcription), delimiter="\t")
    lines: dict[tuple[str, str, str, str], list[str]] = {}
    scores = []
    for row in rows:
        if row.get("level") != "5" or not (word := (row.get("text") or "").strip()):
            continue
        try:
            confidence = float(row["conf"])
        except (ValueError, TypeError):
            continue
        if confidence < 0:
            continue
        scores.append(confidence)
        key = tuple(row.get(item, "") for item in ("block_num", "par_num", "line_num", "page_num"))
        lines.setdefault(key, []).append(word)
    return "\n".join(" ".join(words) for words in lines.values()).strip(), (sum(scores) / len(scores) if scores else None)


def _render(document, index: int):
    dpi = int(os.getenv("OCR_RENDER_DPI", "180"))
    if not 120 <= dpi <= 240:
        raise ExtractionError("resource_limit", "OCR rendering DPI is outside the supported range")
    page = document[index]
    try:
        width, height = page.get_size()
        pixels = width * height * (dpi / 72) ** 2
        if pixels > int(os.getenv("OCR_MAX_PAGE_PIXELS", "14000000")) or max(width, height) * dpi / 72 > 6000:
            raise ExtractionError("resource_limit", "PDF page dimensions exceed OCR budget")
        return page.render(scale=dpi / 72).to_pil()
    finally:
        page.close()


def extract_page(native_page, rendered_document, page_number: int, language: str = "eng") -> PageResult:
    """Prefer native text; OCR image-only pages or substantial non-overlapping image regions."""
    words = native_page.extract_words(x_tolerance=2, y_tolerance=3)
    if len(words) > 20000:
        raise ExtractionError("resource_limit", "PDF page has excessive text geometry")
    native = (native_page.extract_text(x_tolerance=2, y_tolerance=3) or "").strip()
    coverage = _image_coverage(native_page)
    warnings = []
    printable = [character for character in native if not character.isspace()]
    corrupt = bool(printable and (native.count("\ufffd") > 0 or
              sum(character.isalpha() for character in printable) / len(printable) < 0.35))
    if corrupt:
        warnings.append(f"unreliable_text_layer_page:{page_number}")
    if not words and not native_page.images:
        marks = sum(len(getattr(native_page, name, ()) or ()) for name in ("curves", "rects", "lines"))
        if marks > 10:
            return PageResult([], "uncertain", None, [f"vector_content_unverified_page:{page_number}"], True)
        return PageResult([], "blank", None, [f"blank_page:{page_number}"])
    # OCR image regions that are substantial and have little or no native text.
    width, height = float(native_page.width), float(native_page.height)
    regions = []
    for source_image in native_page.images:
        try:
            box = (max(0., float(source_image["x0"])), max(0., float(source_image["top"])),
                   min(width, float(source_image["x1"])), min(height, float(source_image["bottom"])))
        except (KeyError, TypeError, ValueError):
            warnings.append(f"image_extent_unknown_page:{page_number}")
            continue
        area = max(0., box[2] - box[0]) * max(0., box[3] - box[1]) / max(1., width * height)
        inside = [word for word in words if box[0] <= float(word["x0"]) < box[2]
                  and box[1] <= float(word["top"]) < box[3]]
        if area >= 0.03 and (not inside or corrupt or area >= 0.5 and len(inside) < 40):
            regions.append((box, bool(inside)))
    ocr_needed = bool(native_page.images and (not words or regions or coverage is None))
    if not ocr_needed:
        if native_page.images:
            warnings.append(f"decorative_or_small_image_page:{page_number}")
        if not native:
            return PageResult([], "uncertain", None, [f"empty_text_page:{page_number}"], True)
        return PageResult([ParsedBlock(native, "paragraph", {"format": "pdf", "page": page_number,
                          "extraction_method": "native"})], "native", None, warnings, corrupt,
                          [_candidate("native", native)])
    image = _render(rendered_document, page_number - 1)
    try:
        dark_fraction = _dark_pixel_fraction(image)
        layout_warnings = _scan_layout_warnings(image, page_number) if not native else []
        # For a mixed page, crop only non-text image regions to avoid duplicating
        # surrounding native text. Full-page images with hidden text are compared.
        items = []
        targets = regions if words and regions else [((0., 0., width, height), bool(words))]
        for box, overlaps in targets:
            scale_x, scale_y = image.width / width, image.height / height
            crop = image.crop((int(box[0] * scale_x), int(box[1] * scale_y),
                               int(box[2] * scale_x), int(box[3] * scale_y)))
            try:
                recognized, confidence = _ocr(crop, language)
            finally:
                crop.close()
            items.append((box, overlaps, recognized, confidence))
    finally:
        image.close()
    warnings.extend(layout_warnings)
    # A PDF often exposes the same scan through several overlapping image XObjects.
    # OCRing each region is useful evidence, but it must not duplicate source prose.
    raw_items = list(items)
    unique_items = []
    for item in items:
        if item[2] and any(repeated_candidate(item[2], previous[2]) for previous in unique_items):
            warnings.append(f"duplicate_ocr_region_recovered_page:{page_number}")
            continue
        unique_items.append(item)
    items = unique_items
    recognized = "\n".join(item[2] for item in items if item[2])
    scores = [item[3] for item in items if item[3] is not None]
    confidence = sum(scores) / len(scores) if scores else None
    candidates = ([_candidate("native", native)] if native else []) + [
        _candidate("tesseract", text, score, box) for box, _, text, score in raw_items if text]
    if not recognized:
        if not native and dark_fraction < 0.0002:
            return PageResult([], "blank", None, [f"blank_page:{page_number}"])
        return PageResult([ParsedBlock(native, "paragraph", {"format": "pdf", "page": page_number,
                           "extraction_method": "native"})] if native else [],
                          "uncertain", confidence, [f"unverified_image_page:{page_number}"], True,
                          candidates)
    if confidence is None or confidence < float(os.getenv("OCR_MIN_MEAN_CONFIDENCE", "45")):
        warnings.append(f"low_ocr_confidence_page:{page_number}")
    if corrupt:
        return PageResult([ParsedBlock(recognized, "paragraph", {"format": "pdf", "page": page_number,
                           "extraction_method": "ocr"})], "ocr", confidence, warnings, True,
                           candidates)
    if native:
        # Avoid duplicate hidden text layers. A genuinely mixed page requires review of ordering.
        simplified = lambda value: "".join(ch.lower() for ch in value if ch.isalnum())
        if (simplified(recognized) in simplified(native) or simplified(native) in simplified(recognized)
                or repeated_candidate(native, recognized)):
            native_quality = assess_text(native)
            ocr_quality = assess_text(recognized, confidence)
            use_ocr = ocr_quality.score > native_quality.score + 0.12
            selected = recognized if use_ocr else native
            method = "ocr" if use_ocr else "native"
            warnings.append(f"overlapping_text_recovered_page:{page_number}")
            return PageResult([ParsedBlock(selected, "paragraph", {"format": "pdf", "page": page_number,
                              "extraction_method": method})], method, confidence, warnings,
                              bool(corrupt and not use_ocr), candidates)
        warnings.append(f"hybrid_reading_order_review_page:{page_number}")
        native_top = min(float(word["top"]) for word in words)
        native_bottom = max(float(word["bottom"]) for word in words)
        positioned = [(native_top, ParsedBlock(native, "paragraph", {"format": "pdf",
                        "page": page_number, "extraction_method": "native"}))]
        positioned.extend((box[1], ParsedBlock(text, "paragraph", {"format": "pdf", "page": page_number,
                           "bbox": list(box), "extraction_method": "ocr"}))
                          for box, _, text, _ in items if text)
        blocks = [block for _, block in sorted(positioned, key=lambda item: item[0])]
        if any(overlaps or box[1] < native_bottom and box[3] > native_top
               for box, overlaps, text, _ in items if text):
            warnings.append(f"overlapping_text_layers_page:{page_number}")
            native_quality = assess_text(native)
            ocr_quality = assess_text(recognized, confidence)
            native_lexical = english_function_word_ratio(native)
            ocr_lexical = english_function_word_ratio(recognized)
            ocr_lexical_support = (language.startswith("eng") and
                ocr_lexical >= 0.28 and ocr_lexical >= native_lexical + 0.20)
            native_lexical_support = (language.startswith("eng") and
                native_lexical >= 0.28 and native_lexical >= ocr_lexical + 0.20)
            if (len(recognized) >= 80 and confidence is not None and confidence >= 40
                    and (ocr_quality.score >= native_quality.score + 0.035 or ocr_lexical_support)):
                warnings.append(f"overlapping_text_candidate_selected_page:{page_number}")
                return PageResult([ParsedBlock(recognized, "paragraph", {"format": "pdf",
                    "page": page_number, "extraction_method": "ocr"})],
                    "uncertain", confidence, warnings, True, candidates)
            if len(native) >= 80 and (native_quality.score >= ocr_quality.score + 0.035 or native_lexical_support):
                warnings.append(f"overlapping_text_candidate_selected_page:{page_number}")
                return PageResult([ParsedBlock(native, "paragraph", {"format": "pdf",
                    "page": page_number, "extraction_method": "native"})],
                    "uncertain", confidence, warnings, True, candidates)
            return PageResult(blocks, "uncertain", confidence, warnings, True, candidates)
        return PageResult(blocks, "hybrid", confidence, warnings, True, candidates)
    blocks = [ParsedBlock(recognized, "paragraph", {"format": "pdf", "page": page_number,
              "extraction_method": "ocr"})]
    return PageResult(blocks, "ocr", confidence, warnings, bool(warnings), candidates)


def open_documents(path: Path):
    """Caller closes both handles after processing one page at a time."""
    try:
        native = pdfplumber.open(path)
        rendered = pdfium.PdfDocument(str(path))
    except Exception as exc:
        raise ExtractionError("invalid_pdf", "PDF could not be opened") from exc
    if len(native.pages) != len(rendered):
        native.close()
        rendered.close()
        raise ExtractionError("incomplete_document", "PDF page counts disagree")
    return native, rendered
