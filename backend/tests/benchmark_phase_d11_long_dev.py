"""Opt-in, isolated Dev ingestion of 120 generated scanned pages.

Run from backend with FOLIORYN_D11_LIVE=1 after the existing smoke guard
confirms Neon Dev, local storage, isolated Qdrant, and Ollama. No LLM call.
Creates a new test-owned account/book and retains it for reconciliation.
"""

import ctypes
from ctypes import wintypes
import argparse
import gc
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import time
import uuid

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
load_dotenv(Path(__file__).resolve().parents[1] / ".env")
from d11_pdf_fixtures import image_pdf, scanned_page
from smoke_phase_d11_dev import guard, checked
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.main import app
from app.models import Book, ExtractionPage, ExtractionRun, IngestionJob, RetrievalChunk
from app.services import ingestion_jobs
from app.services import local_storage


def _rss(handle):
    if os.name != "nt":
        return 0
    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD),
                    ("peak_working_set", ctypes.c_size_t), ("working_set", ctypes.c_size_t),
                    ("quota_peak_paged", ctypes.c_size_t), ("quota_paged", ctypes.c_size_t),
                    ("quota_peak_nonpaged", ctypes.c_size_t), ("quota_nonpaged", ctypes.c_size_t),
                    ("pagefile", ctypes.c_size_t), ("peak_pagefile", ctypes.c_size_t)]
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    api = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    return int(counters.working_set) if api(wintypes.HANDLE(handle), ctypes.byref(counters), counters.cb) else 0


def _process_tree_rss():
    if os.name != "nt":
        return 0, 0
    class Entry(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD),
                    ("pid", wintypes.DWORD), ("default_heap", ctypes.c_void_p),
                    ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                    ("parent_pid", wintypes.DWORD), ("priority", wintypes.LONG),
                    ("flags", wintypes.DWORD), ("name", wintypes.WCHAR * 260)]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
    children = 0
    if snapshot != wintypes.HANDLE(-1).value:
        entry = Entry()
        entry.size = ctypes.sizeof(entry)
        if kernel.Process32FirstW(snapshot, ctypes.byref(entry)):
            while True:
                if entry.parent_pid == os.getpid():
                    kernel.OpenProcess.restype = wintypes.HANDLE
                    handle = kernel.OpenProcess(0x1000 | 0x0400, False, entry.pid)
                    if handle:
                        children += _rss(handle)
                        kernel.CloseHandle(handle)
                if not kernel.Process32NextW(snapshot, ctypes.byref(entry)):
                    break
        kernel.CloseHandle(snapshot)
    return _rss(kernel.GetCurrentProcess()), children


def _monitor(stop, metrics):
    while not stop.wait(0.025):
        parent, children = _process_tree_rss()
        metrics["parent_peak"] = max(metrics["parent_peak"], parent)
        metrics["child_peak"] = max(metrics["child_peak"], children)
        metrics["combined_peak"] = max(metrics["combined_peak"], parent + children)
        # The worker's temporary source file is bounded by the upload ceiling.
        try:
            current = sum(file.stat().st_size for file in ingestion_jobs.TEMP_ROOT.rglob("*") if file.is_file())
            metrics["temp_peak"] = max(metrics["temp_peak"], current)
        except OSError:
            pass


def main():
    guard()
    parser = argparse.ArgumentParser()
    parser.add_argument("--pages", type=int, default=120, choices=(120, 300))
    args = parser.parse_args()
    tag = uuid.uuid4().hex[:12]
    n = args.pages
    pages = []
    for page in range(1, n + 1):
        lines = [f"Chapter {1 + (page - 1) // 20}. Page {page:03d} of the synthetic voyage.",
                 f"Mara and Ilya carried the silver compass toward beacon {page:03d}.",
                 "They crossed the quiet bridge and described the northern harbor.",
                 "This generated page has a distinct source anchor for retrieval."]
        pages.append(scanned_page(lines, jpeg_quality=65 if n == 300 else 88))
    pdf = image_pdf(pages)
    del pages
    gc.collect()
    if len(pdf) >= 25 * 1024 * 1024:
        raise RuntimeError("Generated PDF exceeded upload ceiling")
    headers = {"X-Folioryn-Request": "1", "Origin": os.getenv("FRONTEND_ORIGIN", "http://127.0.0.1:3000")}
    with TestClient(app) as client:
        account = checked(client.post("/auth/register", json={"email": f"d11-long-{tag}@example.test",
            "password": secrets.token_urlsafe(24)}, headers=headers), 201)
        uploaded = checked(client.post("/ingestion/upload", files={"file":
            (f"d11-long-{tag}.pdf", pdf, "application/pdf")}, headers=headers), 202)
        book_id, job_id = uploaded["book_id"], uploaded["id"]
        print(json.dumps({"tag": tag, "owner_id": account["id"], "book_id": book_id,
                          "job_id": job_id, "pages": n, "pdf_bytes": len(pdf)}), flush=True)
        del pdf
        gc.collect()
        metrics = {"parent_peak": 0, "child_peak": 0, "combined_peak": 0, "temp_peak": 0}
        stop = threading.Event()
        watcher = threading.Thread(target=_monitor, args=(stop, metrics), daemon=True)
        watcher.start()
        started = time.perf_counter()
        status = None
        stage_seconds = {}
        try:
            for _ in range(15):
                status = checked(client.get(f"/ingestion/jobs/{job_id}"), 200)
                if status["status"] in {"ready", "failed", "needs_review", "ocr_required", "canceled"}:
                    break
                stage = status["stage"]
                stage_started = time.perf_counter()
                ingestion_jobs.run_once(SessionLocal, "d11-long-" + tag, job_id)
                stage_seconds[stage] = stage_seconds.get(stage, 0) + time.perf_counter() - stage_started
                time.sleep(0.2)
        finally:
            stop.set()
            watcher.join(timeout=2)
        elapsed = time.perf_counter() - started
        status = checked(client.get(f"/ingestion/jobs/{job_id}"), 200)
        with SessionLocal() as db:
            job = db.get(IngestionJob, job_id)
            book = db.get(Book, book_id)
            runs = db.scalars(select(ExtractionRun).where(ExtractionRun.job_id == job_id)).all()
            checkpoints = db.scalars(select(ExtractionPage).where(ExtractionPage.run_id == runs[-1].id)).all() if runs else []
            chunks = db.scalars(select(RetrievalChunk).where(RetrievalChunk.book_id == book_id)).all()
            page_methods = {method: sum(p.method == method for p in checkpoints)
                            for method in {p.method for p in checkpoints}}
            result = {"tag": tag, "status": status["status"], "stage": status["stage"],
                "error_code": job.error_code, "elapsed_seconds": round(elapsed, 2),
                "pages_per_second": round(n / elapsed, 3), "processed_pages": len(checkpoints),
                "page_methods": page_methods, "checkpoint_artifact_bytes": sum(
                    len(local_storage.read_bytes(p.artifact_key)) for p in checkpoints),
                "stage_seconds": {k: round(v, 2) for k, v in stage_seconds.items()},
                "chunks": len(chunks),
                "indexed_chunks": job.indexed_chunks, "source_characters": book.character_count,
                "parent_peak_rss_mib": round(metrics["parent_peak"] / 1048576, 2),
                "child_peak_rss_mib": round(metrics["child_peak"] / 1048576, 2),
                "combined_peak_rss_mib": round(metrics["combined_peak"] / 1048576, 2),
                "temp_peak_mib": round(metrics["temp_peak"] / 1048576, 2)}
            print(json.dumps(result), flush=True)
            if (status["status"] != "ready" or len(checkpoints) != n or
                len(chunks) != job.indexed_chunks or len(chunks) != job.expected_chunks or
                len({p.page_number for p in checkpoints}) != n):
                raise RuntimeError("Long scanned ingestion acceptance failed")


if __name__ == "__main__":
    main()
