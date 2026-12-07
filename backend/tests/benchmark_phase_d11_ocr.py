"""Opt-in local OCR probe. No network, database, vector, or paid provider calls.

Run from backend: python tests/benchmark_phase_d11_ocr.py [--real-pdf PATH]
The optional PDF must be a local, authorized test copy and is never printed.
"""

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from PIL import Image, ImageDraw, ImageFont
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
load_dotenv(Path(__file__).resolve().parents[1] / ".env")
from app.services.ocr_pdf import extract_page, open_documents
from app.services.normalization import build
from app.services.parsers.base import Extraction


def distance(left, right):
    previous = list(range(len(right) + 1))
    for index, item in enumerate(left, 1):
        current = [index]
        for column, other in enumerate(right, 1):
            current.append(min(current[-1] + 1, previous[column] + 1,
                               previous[column - 1] + (item != other)))
        previous = current
    return previous[-1]


def memory_for_process(handle):
    if os.name != "nt":
        return None
    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD),
                    ("peak_working_set", ctypes.c_size_t), ("working_set", ctypes.c_size_t),
                    ("quota_peak_paged", ctypes.c_size_t), ("quota_paged", ctypes.c_size_t),
                    ("quota_peak_nonpaged", ctypes.c_size_t), ("quota_nonpaged", ctypes.c_size_t),
                    ("pagefile", ctypes.c_size_t), ("peak_pagefile", ctypes.c_size_t)]
    value = Counters()
    value.cb = ctypes.sizeof(value)
    getter = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    if not getter(wintypes.HANDLE(handle), ctypes.byref(value), value.cb):
        return None
    return int(value.peak_working_set)


def peak_working_set_bytes():
    return memory_for_process(ctypes.windll.kernel32.GetCurrentProcess()) if os.name == "nt" else None


def pilot(image, expected, language):
    binary = os.getenv("OCR_TESSERACT_EXE", "tesseract")
    tessdata = os.getenv("OCR_TESSDATA_DIR")
    args = [binary, "stdin", "stdout"]
    if tessdata:
        args += ["--tessdata-dir", tessdata]
    args += ["-l", language, "--oem", "1", "--psm", "1"]
    import io
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    started = time.perf_counter()
    process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, shell=False)
    output = {}
    import threading
    def communicate():
        output["text"], _ = process.communicate(input=buffer.getvalue(), timeout=90)
    thread = threading.Thread(target=communicate)
    thread.start()
    child_peak = 0
    while thread.is_alive():
        child_peak = max(child_peak, memory_for_process(process._handle) or 0) if os.name == "nt" else 0
        thread.join(0.005)
    if process.returncode:
        raise RuntimeError("OCR pilot failed")
    actual = " ".join(output["text"].decode("utf-8").split())
    truth = " ".join(expected.split())
    return {"cer": round(distance(actual, truth) / max(1, len(truth)), 4),
            "wer": round(distance(actual.split(), truth.split()) / max(1, len(truth.split())), 4),
            "seconds": round(time.perf_counter() - started, 3),
            "child_peak_rss_mib": round(child_peak / 1048576, 2) if child_peak else None,
            "png_mib": round(buffer.tell() / 1048576, 3)}


def image_with_text(text, font):
    picture = Image.new("RGB", (2400, 260), "white")
    ImageDraw.Draw(picture).text((42, 60), text, font=ImageFont.truetype(font, 48), fill="black")
    return picture


def real_pdf(path):
    started = time.perf_counter()
    baseline = peak_working_set_bytes()
    native, rendered = open_documents(path)
    try:
        blocks, warnings, methods = [], [], []
        for page_number, page in enumerate(native.pages, 1):
            result = extract_page(page, rendered, page_number, "eng")
            blocks.extend(result.blocks)
            warnings.extend(result.warnings)
            methods.append(result.method)
            page.close()
        extraction_seconds = time.perf_counter() - started
        canonical = build("benchmark-only", "a" * 64,
                          Extraction(blocks, len(native.pages), len(native.pages), warnings),
                          pipeline_version="d1-ocr-v1")
        return {"pages": len(native.pages), "ocr_pages": methods.count("ocr"),
                "native_pages": methods.count("native"), "review_warnings": len(warnings),
                "characters": len(canonical.text), "chunks": len(canonical.chunks),
                "extraction_seconds": round(extraction_seconds, 2),
                "extraction_plus_canonical_seconds": round(time.perf_counter() - started, 2),
                "parent_peak_rss_mib": round((peak_working_set_bytes() or 0) / 1048576, 2),
                "parent_baseline_rss_mib": round((baseline or 0) / 1048576, 2)}
    finally:
        native.close()
        rendered.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--real-pdf", type=Path)
    args = parser.parse_args()
    fonts = {"sans": "C:/Windows/Fonts/arial.ttf", "serif": "C:/Windows/Fonts/times.ttf"}
    english = "The Treasure of the Humble. Maurice Maeterlinck. A quiet voice told the story."
    vietnamese = "Ti\u1ebfng Vi\u1ec7t c\u00f3 d\u1ea5u: Tr\u01b0\u1eddng, Nguy\u1ec5n, chi\u1ebfc thuy\u1ec1n v\u00e0 b\u1ea7u tr\u1eddi."
    french = "Le tr\u00e9sor des humbles. Maurice Maeterlinck raconte une histoire \u00e9trange."
    cases = {"english": (image_with_text(english, fonts["sans"]), english, "eng"),
             "vietnamese": (image_with_text(vietnamese, fonts["sans"]), vietnamese, "vie+eng"),
             "french": (image_with_text(french, fonts["sans"]), french, "fra+eng"),
             "historical_style": (image_with_text(english, fonts["serif"]), english, "eng")}
    cases["rotated"] = (cases["english"][0].rotate(90, expand=True), english, "eng")
    metrics = {name: pilot(*values) for name, values in cases.items()}
    if args.real_pdf:
        metrics["real_pdf"] = real_pdf(args.real_pdf)
    print(json.dumps(metrics, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
