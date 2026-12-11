"""Opt-in, read-only PDF extraction benchmark.

Example: python tests/benchmark_document_v2.py path/to/book.pdf --alice
The source is never uploaded or changed. This is extraction/structure time only.
"""

import argparse
import collections
import ctypes
import hashlib
import json
import re
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from app.services.document_structure import STRUCTURE_VERSION, pdf_outline, structure_pdf
from app.services.normalization import build
from app.services.ocr_pdf import extract_page, open_documents
from app.services.parsers.base import Extraction, ParsedBlock


ALICE_HASH = "21ccde5fdb5005144124d7c5fd2a5200615b038fba0364ff70831e5794722b60"
ALICE_CHAPTER_PAGES = [19, 33, 47, 59, 76, 92, 111, 128, 146, 163, 178, 192]


def edit_distance(left: list[str] | str, right: list[str] | str) -> int:
    previous = list(range(len(right) + 1))
    for index, item in enumerate(left, 1):
        current = [index]
        for other_index, other in enumerate(right, 1):
            current.append(min(current[-1] + 1, previous[other_index] + 1,
                               previous[other_index - 1] + (item != other)))
        previous = current
    return previous[-1]


def snippet_error(reference: str, candidate: str) -> dict:
    tokens = lambda value: re.findall(r"[\w]+(?:[-'][\w]+)*", value.casefold())
    expected, actual = tokens(reference), tokens(candidate)
    if not actual:
        return {"cer": 1.0, "wer": 1.0}
    best = (float("inf"), [])
    for width in range(max(1, len(expected) - 4), len(expected) + 5):
        for start in range(max(1, len(actual) - width + 1)):
            window = actual[start:start + width]
            distance = edit_distance(expected, window)
            if distance < best[0]:
                best = (distance, window)
    expected_chars, actual_chars = "".join(expected), "".join(best[1])
    return {"cer": round(edit_distance(expected_chars, actual_chars) / max(1, len(expected_chars)), 4),
            "wer": round(best[0] / max(1, len(expected)), 4)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--alice", action="store_true")
    parser.add_argument("--language", default="eng")
    args = parser.parse_args()
    digest = hashlib.sha256(args.pdf.read_bytes()).hexdigest()
    if args.alice and digest != ALICE_HASH:
        raise SystemExit("Alice fixture hash does not match")

    peak = [0]
    memory_scope = ["process_tree"]
    stop = threading.Event()
    def sample_memory():
        try:
            import psutil
            parent = psutil.Process()
            while not stop.wait(0.05):
                processes = [parent] + parent.children(recursive=True)
                rss = sum(process.memory_info().rss for process in processes if process.is_running())
                peak[0] = max(peak[0], rss)
        except ImportError:
            if sys.platform != "win32":
                memory_scope[0] = "unavailable"
                return
            memory_scope[0] = "worker_only"
            class Counters(ctypes.Structure):
                _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
            counters = Counters()
            counters.cb = ctypes.sizeof(counters)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            while not stop.wait(0.05):
                if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                    peak[0] = max(peak[0], counters.PeakWorkingSetSize)
    sampler = threading.Thread(target=sample_memory, daemon=True)
    sampler.start()
    start = time.perf_counter()
    native, rendered = open_documents(args.pdf)
    blocks: list[ParsedBlock] = []
    methods = collections.Counter()
    warnings = []
    review_pages = []
    page_seconds = {}
    truth = None
    quality_samples = []
    if args.alice:
        truth = json.loads((Path(__file__).parent / "fixtures" /
            "document_v2_alice_ground_truth.json").read_text(encoding="utf-8"))
        if truth["source_sha256"] != digest:
            raise SystemExit("Ground-truth source hash does not match")
    try:
        for number, page in enumerate(native.pages, 1):
            began = time.perf_counter()
            try:
                result = extract_page(page, rendered, number, args.language)
            finally:
                page.close()
            page_seconds[number] = round(time.perf_counter() - began, 4)
            methods[result.method] += 1
            blocks.extend(result.blocks)
            warnings.extend(result.warnings)
            if result.needs_review:
                review_pages.append(number)
            if truth:
                for sample in truth["snippets"]:
                    if sample["page"] == number:
                        quality_samples.append({"page": number,
                            "selected": snippet_error(sample["text"],
                                " ".join(block.text for block in result.blocks)),
                            "candidates": [{"engine": candidate["engine"],
                                **snippet_error(sample["text"], candidate["text"])}
                                for candidate in result.candidates]})
        extraction_seconds = time.perf_counter() - start
        outline, outline_warnings = pdf_outline(args.pdf)
        structured = structure_pdf(Extraction(blocks, len(native.pages), len(native.pages),
            warnings + outline_warnings, bool(review_pages)), outline)
        canonical = build("benchmark", digest, structured, 10_000_000,
                          pipeline_version=STRUCTURE_VERSION)
    finally:
        native.close()
        rendered.close()
        stop.set()
        sampler.join(timeout=1)
    if not peak[0]:
        memory_scope[0] = "unavailable"
    main_chapters = [chapter for chapter in canonical.chapters if chapter["role"] == "main"]
    result = {"sha256": digest, "pages": sum(methods.values()),
              "methods": dict(methods), "review_pages": review_pages,
              "warning_count": len(structured.warnings),
              "warning_codes": dict(collections.Counter(w.rsplit("_page:", 1)[0]
                    for w in structured.warnings)),
              "chapters_total": len(canonical.chapters), "chapters_main": len(main_chapters),
              "chapter_pages": [chapter["locator"].get("page") for chapter in main_chapters],
              "source_characters": len(canonical.text),
              "extraction_seconds": round(extraction_seconds, 3),
              "structure_seconds": round(time.perf_counter() - start - extraction_seconds, 3),
              "peak_rss_mb": round(peak[0] / 1048576, 1) if peak[0] else None,
              "memory_scope": memory_scope[0],
              "slowest_pages": sorted(page_seconds.items(), key=lambda item: item[1], reverse=True)[:10]}
    if args.alice:
        result["chapter_boundaries_match"] = result["chapter_pages"] == ALICE_CHAPTER_PAGES
        result["manual_snippets"] = quality_samples
        result["nontext_pages_reviewed"] = truth["nontext_pages"]
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
