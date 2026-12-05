"""Opt-in parser-only PDF resource probe with a synthetic 400-page source."""

import ctypes
from ctypes import wintypes
import json
import os
import tempfile
import time
import tracemalloc
from pathlib import Path

from benchmark_phase_d1 import make_pdf

from app.services.parsers.pdf import extract


def peak_working_set_bytes() -> int | None:
    if os.name != "nt":
        return None

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("page_faults", wintypes.DWORD),
                    ("peak_working_set", ctypes.c_size_t), ("working_set", ctypes.c_size_t),
                    ("quota_peak_paged_pool", ctypes.c_size_t),
                    ("quota_paged_pool", ctypes.c_size_t),
                    ("quota_peak_nonpaged_pool", ctypes.c_size_t),
                    ("quota_nonpaged_pool", ctypes.c_size_t),
                    ("pagefile_usage", ctypes.c_size_t),
                    ("peak_pagefile_usage", ctypes.c_size_t)]

    counters = Counters()
    counters.cb = ctypes.sizeof(Counters)
    process = ctypes.windll.kernel32.GetCurrentProcess()
    getter = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    getter.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    getter.restype = wintypes.BOOL
    ok = getter(process, ctypes.byref(counters), counters.cb)
    return int(counters.peak_working_set) if ok else None


def main():
    with tempfile.TemporaryDirectory(prefix="folioryn-pdf-probe-") as folder:
        path = Path(folder) / "synthetic-400.pdf"
        path.write_bytes(make_pdf(400))
        tracemalloc.start()
        start = time.perf_counter()
        result = extract(path)
        elapsed = time.perf_counter() - start
        _, peak_python = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        rss = peak_working_set_bytes()
        print(json.dumps({"pages": result.processed_sections, "blocks": len(result.blocks),
            "warnings": len(result.warnings), "needs_review": result.needs_review,
            "elapsed_seconds": round(elapsed, 2),
            "peak_python_mib": round(peak_python / 1048576, 2),
            "peak_process_rss_mib": round(rss / 1048576, 2) if rss is not None else None}))


if __name__ == "__main__":
    main()
