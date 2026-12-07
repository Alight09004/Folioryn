"""Explicit opt-in Dev E2E. Leaves uniquely named test data for reconciliation.

Run from backend only after verifying .env isolation:
    $env:FOLIORYN_D11_LIVE='1'; ./.venv/Scripts/python.exe tests/smoke_phase_d11_dev.py
"""

import os
from pathlib import Path
import secrets
import sys
import time
import uuid

from dotenv import load_dotenv
from sqlalchemy.engine import make_url

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database import SessionLocal
from app.main import app
from app.services.ingestion_jobs import run_once as ingest_once
from app.services.translation_worker import run_once as translate_once
from test_phase_d11_ocr import make_scanned_pdf


def guard():
    if os.getenv("FOLIORYN_D11_LIVE") != "1":
        raise SystemExit("Live Dev smoke requires explicit opt-in")
    expected = os.environ["MIGRATION_EXPECTED_ENDPOINT"]
    runtime = make_url(os.environ["DATABASE_URL"])
    direct = make_url(os.environ["MIGRATION_DATABASE_URL"])
    if not (runtime.host or "").startswith(expected + "-pooler.") or not (
        (direct.host or "").startswith(expected + ".") and
        runtime.database == direct.database and runtime.username == direct.username and
        os.getenv("STORAGE_BACKEND") == "local" and
        "folioryn_dev" in os.getenv("QDRANT_PATH", "") and
        os.getenv("LLM_PROVIDER") == "ollama" and
        os.getenv("PHASE_D1_PRIVATE_ENABLED") == "1" and
        os.getenv("PHASE_C_PRIVATE_ENABLED") == "1"
    ):
        raise SystemExit("Dev isolation guard failed")
    with SessionLocal() as db:
        if db.execute(text("select version_num from alembic_version")).scalar_one() != "0008_page_extraction":
            raise SystemExit("Migration 0008 is required on Dev")


def checked(response, status):
    if response.status_code != status:
        raise RuntimeError(f"HTTP contract failed: {response.request.url.path} returned {response.status_code}")
    return response.json()


def main():
    guard()
    tag = uuid.uuid4().hex[:12]
    password = secrets.token_urlsafe(24)
    headers = {"X-Folioryn-Request": "1", "Origin": os.getenv("FRONTEND_ORIGIN", "http://127.0.0.1:3000")}
    story = ("CHAPTER ONE\n"
             "Mara carried the silver compass across the bridge.\n"
             "Ilya asked where the needle pointed. Mara answered that it pointed to the northern lighthouse.\n"
             "At dusk they returned to the harbor and kept the compass safe.")
    pdf = make_scanned_pdf(story)
    with TestClient(app) as client:
        account = checked(client.post("/auth/register", json={"email": f"ocr-smoke-{tag}@example.test",
                                                         "password": password}, headers=headers), 201)
        if checked(client.get("/storage/books"), 200):
            raise RuntimeError("New test user did not start with an empty library")
        uploaded = checked(client.post("/ingestion/upload", files={"file":
            (f"ocr-smoke-{tag}.pdf", pdf, "application/pdf")}, headers=headers), 202)
        book_id, ingestion_id = uploaded["book_id"], uploaded["id"]
        print("test_tag=", tag, "book_id=", book_id, "owner_id=", account["id"])
        for _ in range(7):
            status = checked(client.get(f"/ingestion/jobs/{ingestion_id}"), 200)
            if status["status"] in {"ready", "failed", "needs_review", "ocr_required"}:
                break
            ingest_once(SessionLocal, "d11-smoke-" + tag, ingestion_id)
        print("ingestion=", status["status"], status["stage"], status["processed_sections"],
              status["expected_sections"], status["indexed_chunks"], status["expected_chunks"])
        if status["status"] != "ready":
            raise RuntimeError("Synthetic scanned PDF was not ready")
        book = checked(client.get(f"/storage/books/{book_id}"), 200)
        print("source_language=", book["source_language"])
        chapters = checked(client.get(f"/translation/books/{book_id}/chapters"), 200)
        if not chapters:
            raise RuntimeError("Canonical chapters were not created")
        chapter_id = chapters[0]["id"]
        source = checked(client.get(f"/ingestion/books/{book_id}/chapters/{chapter_id}/source"), 200)
        if not source["units"] or not all(unit["locator"].get("page") == 1 for unit in source["units"]):
            raise RuntimeError("OCR source provenance was lost")
        search = checked(client.get("/books/search", params={"q": "silver compass northern lighthouse",
                                                              "book_id": book_id}), 200)
        hits = search["results"]
        if not hits or any(hit["book_id"] != book_id or hit["source_locator"].get("page") != 1 for hit in hits):
            raise RuntimeError("Search or page citation failed")
        print("search_hits=", len(hits), "citation_page=", hits[0]["source_locator"]["page"])
        created = checked(client.post(f"/translation/books/{book_id}/jobs", json={
            "target_language": "Vietnamese", "max_requests": 5, "max_tokens": 20000,
            "max_batch_units": 1, "max_attempts": 2}, headers=headers), 202)
        translation_id = created["id"]
        for _ in range(9):
            current = checked(client.get(f"/translation/jobs/{translation_id}"), 200)
            if current["status"] in {"completed", "failed", "budget_exhausted", "needs_review"}:
                break
            translate_once(SessionLocal, "d11-smoke-" + tag, translation_id)
            time.sleep(0.2)
        print("translation=", current["status"], current["completed_units"], current["total_units"],
              "requests=", current["requests_used"])
        reader = checked(client.get(f"/translation/books/{book_id}/chapters/{chapter_id}/reader",
                                    params={"target_language": "Vietnamese"}), 200)
        aligned = [unit for unit in reader["units"] if unit["original"] and unit["translated"]]
        print("reader_aligned_units=", len(aligned))
        if not aligned:
            raise RuntimeError("OCR-derived translation was not visible in Reader")
        answer = checked(client.post("/chat/ask", json={"book_id": book_id,
            "question": "Where did Mara carry the silver compass?", "top_k": 2}, headers=headers), 200)
        print("chat_status=", answer.get("status"), "citations=", len(answer.get("citations", [])))
        if not answer.get("citations"):
            raise RuntimeError("Book chat provided no citation")
        with TestClient(app) as outsider:
            checked(outsider.post("/auth/register", json={"email": f"ocr-outsider-{tag}@example.test",
                "password": secrets.token_urlsafe(24)}, headers=headers), 201)
            private = outsider.get(f"/storage/books/{book_id}")
            private_source = outsider.get(f"/ingestion/books/{book_id}/chapters/{chapter_id}/source")
            private_job = outsider.get(f"/ingestion/jobs/{ingestion_id}")
            private_search = checked(outsider.get("/books/search", params={"q": "silver compass"}), 200)
            if any(response.status_code != 404 for response in (private, private_source, private_job)) or private_search["results"]:
                raise RuntimeError("Cross-user OCR content isolation failed")
            print("cross_user_direct_and_search=denied")
        print("PASS: opt-in Dev OCR E2E; test artifacts intentionally retained")


if __name__ == "__main__":
    main()
