"""Opt-in 100-page scanned PDF crash/restart test on guarded isolated Dev.

Run only with FOLIORYN_D11_LIVE=1 and after stopping the other Dev ingestion
worker. Creates and retains uniquely tagged test-owned metadata and objects.
"""

import hashlib
import json
import os
from pathlib import Path
import secrets
import sys
import time
import uuid

from dotenv import load_dotenv
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
load_dotenv(Path(__file__).resolve().parents[1] / ".env")
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.main import app
from app.models import ExtractionPage, ExtractionRun, IngestionJob, RetrievalChunk
from app.services import ingestion_jobs, local_storage, ocr_pdf
from d11_pdf_fixtures import image_pdf, scanned_page
from smoke_phase_d11_dev import guard, checked


def main():
    guard()
    tag = uuid.uuid4().hex[:12]
    pages = [scanned_page([f"Chapter {1 + (page - 1) // 20}. Test page {page:03d}.",
                           f"Mara carries the silver compass to beacon {page:03d}.",
                           "Ilya reads a letter beside the northern harbor."])
             for page in range(1, 101)]
    pdf = image_pdf(pages)
    headers = {"X-Folioryn-Request": "1", "Origin": os.getenv("FRONTEND_ORIGIN", "http://127.0.0.1:3000")}
    with TestClient(app) as client:
        account = checked(client.post("/auth/register", json={"email": f"d11-restart-{tag}@example.test",
            "password": secrets.token_urlsafe(24)}, headers=headers), 201)
        uploaded = checked(client.post("/ingestion/upload", files={"file":
            (f"d11-restart-{tag}.pdf", pdf, "application/pdf")}, headers=headers), 202)
        book_id, job_id = uploaded["book_id"], uploaded["id"]
        print(json.dumps({"tag": tag, "owner_id": account["id"], "book_id": book_id,
                          "job_id": job_id, "pages": 100, "pdf_bytes": len(pdf)}), flush=True)
        original = ocr_pdf.extract_page
        calls = []
        def interrupt(page, document, number, language):
            calls.append(number)
            if number == 51:
                raise SystemExit("Synthetic worker termination after page 50 checkpoint")
            return original(page, document, number, language)
        ocr_pdf.extract_page = interrupt
        started = time.perf_counter()
        try:
            ingestion_jobs.run_once(SessionLocal, "d11-crash-" + tag, job_id)
            raise RuntimeError("Crash injection did not fire")
        except SystemExit:
            pass
        finally:
            ocr_pdf.extract_page = original
        with SessionLocal() as db:
            job = db.get(IngestionJob, job_id)
            old_token = job.lease_token
            run = db.scalar(select(ExtractionRun).where(ExtractionRun.job_id == job_id))
            before = db.scalars(select(ExtractionPage).where(ExtractionPage.run_id == run.id)
                                .order_by(ExtractionPage.page_number)).all()
            if len(before) != 50 or [p.page_number for p in before] != list(range(1, 51)):
                raise RuntimeError("Crash checkpoint did not preserve exactly 50 pages")
            first_artifact = before[0].artifact_sha256
            if hashlib.sha256(local_storage.read_bytes(before[0].artifact_key)).hexdigest() != first_artifact:
                raise RuntimeError("First checkpoint artifact changed")
            job.lease_expires_at = ingestion_jobs.db_now(db) - ingestion_jobs.timedelta(seconds=1)
            db.commit()
        claimed = ingestion_jobs.claim(SessionLocal, "d11-resumed-" + tag, job_id)
        if not claimed or claimed[1] == old_token:
            raise RuntimeError("Expired worker was not fenced")
        with SessionLocal() as db:
            if ingestion_jobs.owns(db, job_id, old_token):
                raise RuntimeError("Stale worker retained ownership")
            db.rollback()
        resumed_calls = []
        def count(page, document, number, language):
            resumed_calls.append(number)
            return original(page, document, number, language)
        ocr_pdf.extract_page = count
        try:
            ingestion_jobs.process_claim(SessionLocal, *claimed)
        finally:
            ocr_pdf.extract_page = original
        if resumed_calls != list(range(51, 101)):
            raise RuntimeError("Recovery repeated or omitted page OCR")
        for _ in range(4):
            state = checked(client.get(f"/ingestion/jobs/{job_id}"), 200)
            if state["status"] in {"ready", "failed", "needs_review"}:
                break
            ingestion_jobs.run_once(SessionLocal, "d11-resumed-" + tag, job_id)
        elapsed = time.perf_counter() - started
        with SessionLocal() as db:
            job = db.get(IngestionJob, job_id)
            run = db.scalar(select(ExtractionRun).where(ExtractionRun.job_id == job_id))
            after = db.scalars(select(ExtractionPage).where(ExtractionPage.run_id == run.id)
                               .order_by(ExtractionPage.page_number)).all()
            chunks = db.scalars(select(RetrievalChunk).where(RetrievalChunk.book_id == book_id)
                                .order_by(RetrievalChunk.ordinal)).all()
            if (job.status != "ready" or len(after) != 100 or len(chunks) != job.expected_chunks or
                job.indexed_chunks != len(chunks) or after[0].artifact_sha256 != first_artifact or
                len({p.page_number for p in after}) != 100):
                raise RuntimeError("Recovered long scan failed completeness or idempotency")
            sample = [json.loads(chunks[i].locator_json)["source"].get("page")
                      for i in (0, len(chunks) // 2, len(chunks) - 1)]
            if sample != [1, 51, 100] or len(chunks) != 100:
                raise RuntimeError("New OCR chunk page citations crossed a source page")
            print(json.dumps({"status": job.status, "page_records": len(after),
                "ocr_calls_before_crash": len(calls) - 1, "ocr_calls_after_restart": len(resumed_calls),
                "artifact_reused": after[0].artifact_sha256 == first_artifact,
                "stale_token_fenced": True, "chunks": len(chunks),
                "chunk_sample_pages": sample, "elapsed_seconds": round(elapsed, 2)}), flush=True)


if __name__ == "__main__":
    main()
