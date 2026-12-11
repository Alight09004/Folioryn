"""Explicit opt-in, isolated Dev smoke; leaves only uniquely named test data.

Run with FOLIORYN_STRUCTURE_LIVE=1 after independently verifying the Dev
endpoint, private local object store and isolated local Qdrant path.
"""

import os
import secrets
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import text
from sqlalchemy.engine import make_url

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.main import app
from app.services.ingestion_jobs import run_once as ingest_once
from app.services.source_reprocessing import claim, process_claim
from app.services import source_reprocessing
from test_phase_d11_ocr import make_scanned_pdf


def guard():
    if os.getenv("FOLIORYN_STRUCTURE_LIVE") != "1":
        raise SystemExit("Explicit isolated Dev opt-in is required")
    expected = os.getenv("MIGRATION_EXPECTED_ENDPOINT")
    runtime = make_url(os.getenv("DATABASE_URL", ""))
    direct = make_url(os.getenv("MIGRATION_DATABASE_URL", ""))
    if not (expected == "ep-royal-darkness-bi81b9u9" and
            runtime.host.startswith(expected + "-pooler.") and
            direct.host.startswith(expected + ".") and
            runtime.database == direct.database and
            runtime.username == direct.username and
            os.getenv("STORAGE_BACKEND") == "local" and
            "folioryn_dev" in os.getenv("QDRANT_PATH", "") and
            not os.getenv("QDRANT_URL") and
            os.getenv("PHASE_D1_PRIVATE_ENABLED") == "1"):
        raise SystemExit("Isolated Dev guard failed")
    if os.getenv("AUTO_TRANSLATE_ON_INGESTION") != "0":
        raise SystemExit("Disable auto-translation in the API and every ingestion worker before this smoke")
    with SessionLocal() as db:
        if db.execute(text("select version_num from alembic_version")).scalar_one() != "0017_extraction_review_decisions":
            raise SystemExit("Dev migration 0017 is required")


def checked(response, expected):
    if response.status_code != expected:
        raise RuntimeError(f"{response.request.url.path} returned HTTP {response.status_code}")
    return response.json()


def main():
    guard()
    tag = uuid.uuid4().hex[:12]
    headers = {"X-Folioryn-Request": "1", "Origin": os.getenv("FRONTEND_ORIGIN", "http://127.0.0.1:3000")}
    story = ("Chapter 1\nMara carried a silver compass across the bridge.\n"
             "Ilya asked where the needle pointed. It pointed to the northern lighthouse.\n"
             "Chapter 2\nThey returned to the harbor and recorded the journey.")
    password = "A!" + secrets.token_urlsafe(24)
    email = f"structure-smoke-{tag}@example.test"
    with TestClient(app) as client:
        owner = checked(client.post("/auth/register", headers=headers,
            json={"email": email, "password": password}), 201)
        upload = checked(client.post("/ingestion/upload", headers=headers,
            files={"file": (f"structure-smoke-{tag}.pdf", make_scanned_pdf(story), "application/pdf")}), 202)
        book_id, ingestion_id = upload["book_id"], upload["id"]
        print("test_tag=", tag, "owner_id=", owner["id"], "book_id=", book_id,
              "ingestion_id=", ingestion_id)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            state = checked(client.get(f"/ingestion/jobs/{ingestion_id}"), 200)
            if state["status"] in {"ready", "failed", "needs_review"}:
                break
            if state["status"] == "queued":
                ingest_once(SessionLocal, "structure-smoke-" + tag, ingestion_id)
            else:
                time.sleep(1)
        if state["status"] != "ready":
            raise RuntimeError("Synthetic original ingestion did not reach ready")
        book = checked(client.get(f"/storage/books/{book_id}"), 200)
        old_version = book["canonical_version"]
        old_hits = checked(client.get("/books/search", params={"book_id": book_id,
            "q": "silver compass northern lighthouse"}), 200)["results"]
        if not old_hits or old_hits[0]["canonical_version"] != old_version:
            raise RuntimeError("Active vector search failed before candidate")
        # Exercise the version switch with the same immutable test source.
        # This test-only version string changes IDs without modifying app code.
        source_reprocessing.STRUCTURE_VERSION = "d1-structure-v2-test"
        queued = checked(client.post(f"/ingestion/books/{book_id}/reprocess", headers=headers), 202)
        reprocess_id = queued["id"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(lambda _: claim(SessionLocal), range(2)))
        if len([item for item in claims if item and item[0] == reprocess_id]) != 1:
            raise RuntimeError("Concurrent workers did not claim the job exactly once")
        work = next(item for item in claims if item and item[0] == reprocess_id)
        process_claim(SessionLocal, work[0], "stale-lease-token")
        assert checked(client.get(f"/ingestion/books/{book_id}/reprocess/{reprocess_id}"), 200)["status"] == "running"
        process_claim(SessionLocal, *work)
        state = checked(client.get(f"/ingestion/books/{book_id}/reprocess/{reprocess_id}"), 200)
        if state["status"] == "needs_review":
            checked(client.post(f"/ingestion/books/{book_id}/source-versions/{state['version_id']}/accept-review",
                headers=headers, json={"reason": "Reviewed the synthetic page and its chapter text"}), 200)
        elif state["status"] != "queued":
            raise RuntimeError(f"Candidate preparation failed: {state['error_code']}")
        work = claim(SessionLocal)
        if not work or work[0] != reprocess_id:
            raise RuntimeError("Candidate indexing was not claimed")
        process_claim(SessionLocal, *work)
        state = checked(client.get(f"/ingestion/books/{book_id}/reprocess/{reprocess_id}"), 200)
        if state["status"] != "ready":
            raise RuntimeError(f"Candidate indexing failed: {state['error_code']}")
        versions = checked(client.get(f"/ingestion/books/{book_id}/source-versions"), 200)
        candidate = next(item for item in versions if item["id"] == state["version_id"])
        assert candidate["canonical_version"] != old_version
        assert checked(client.get(f"/storage/books/{book_id}"), 200)["canonical_version"] == old_version
        assert all(hit["canonical_version"] == old_version for hit in checked(
            client.get("/books/search", params={"book_id": book_id,
                "q": "silver compass northern lighthouse"}), 200)["results"])
        with TestClient(app) as other:
            checked(other.post("/auth/register", headers=headers,
                json={"email": f"structure-other-{tag}@example.test",
                      "password": "A!" + secrets.token_urlsafe(24)}), 201)
            checked(other.get(f"/ingestion/books/{book_id}/source-versions"), 404)
            checked(other.post(f"/ingestion/books/{book_id}/source-versions/{candidate['id']}/activate",
                headers=headers, json={"expected_active_version": old_version}), 404)
        with TestClient(app) as second_tab:
            checked(second_tab.post("/auth/login", headers=headers,
                json={"email": email, "password": password}), 200)
            path = f"/ingestion/books/{book_id}/source-versions/{candidate['id']}/activate"
            def activate(tab):
                return tab.post(path, headers=headers,
                    json={"expected_active_version": old_version}).status_code
            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes = sorted(pool.map(activate, (client, second_tab)))
            if outcomes != [200, 409]:
                raise RuntimeError(f"Concurrent activation guard failed: {outcomes}")
        assert checked(client.get(f"/storage/books/{book_id}"), 200)["canonical_version"] == candidate["canonical_version"]
        assert all(hit["canonical_version"] == candidate["canonical_version"] for hit in checked(
            client.get("/books/search", params={"book_id": book_id,
                "q": "silver compass northern lighthouse"}), 200)["results"])
        old_hit = old_hits[0]
        passage = checked(client.get(f"/ingestion/books/{book_id}/source-span", params={
            "canonical_version": old_version, "start": old_hit["source_start"],
            "end": old_hit["source_end"]}), 200)
        assert passage["text"] == old_hit["text"]
        print("reprocess_id=", reprocess_id, "candidate_version_id=", candidate["id"])
        print("synthetic_candidate_activation=PASS concurrent_CAS=PASS old_source_citation=PASS cross_user=PASS")


if __name__ == "__main__":
    main()
