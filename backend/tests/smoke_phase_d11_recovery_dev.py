"""Opt-in Neon Dev crash/restart probe for one test-owned scanned page.

Run from backend with FOLIORYN_D11_LIVE=1. Leaves test-owned artifacts intact.
"""

import secrets
import sys
from datetime import timedelta
from pathlib import Path
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from smoke_phase_d11_dev import app, guard, checked, SessionLocal
from test_phase_d11_ocr import make_scanned_pdf
from app.models import ExtractionPage, ExtractionRun, IngestionJob
from app.services import ingestion_jobs


def main():
    guard()
    tag = uuid.uuid4().hex[:12]
    headers = {"X-Folioryn-Request": "1", "Origin": "http://127.0.0.1:3000"}
    story = ("CHAPTER ONE\nMara found the silver compass beside the harbor.\n"
             "Ilya asked where it pointed. It pointed toward the northern lighthouse.\n"
             "They returned to the bridge at dusk and kept the compass safe.")
    with TestClient(app) as client:
        checked(client.post("/auth/register", json={"email": f"ocr-recovery-{tag}@example.test",
            "password": secrets.token_urlsafe(24)}, headers=headers), 201)
        uploaded = checked(client.post("/ingestion/upload", files={"file":
            (f"ocr-recovery-{tag}.pdf", make_scanned_pdf(story), "application/pdf")}, headers=headers), 202)
        job_id, book_id = uploaded["id"], uploaded["book_id"]
        # Crash after the private page artifact and DB checkpoint are committed.
        original = ingestion_jobs.download_limited
        ingestion_jobs.download_limited = lambda *_: (_ for _ in ()).throw(SystemExit("test crash"))
        try:
            try:
                ingestion_jobs.run_once(SessionLocal, "crash-worker-" + tag, job_id)
            except SystemExit:
                pass
        finally:
            ingestion_jobs.download_limited = original
        with SessionLocal() as db:
            job = db.get(IngestionJob, job_id)
            run = db.scalar(select(ExtractionRun).where(ExtractionRun.job_id == job_id))
            pages = db.scalars(select(ExtractionPage).where(ExtractionPage.run_id == run.id)).all()
            if job.status != "running" or len(pages) != 1:
                raise RuntimeError("Crash checkpoint was not durable")
            old_token, key = job.lease_token, pages[0].artifact_key
            # Simulate lease expiration only on this uniquely test-owned job.
            job.lease_expires_at = ingestion_jobs.db_now(db) - timedelta(seconds=1)
            db.commit()
        for _ in range(5):
            result = checked(client.get(f"/ingestion/jobs/{job_id}"), 200)
            if result["status"] in {"ready", "failed", "needs_review", "ocr_required"}:
                break
            ingestion_jobs.run_once(SessionLocal, "restart-worker-" + tag, job_id)
        with SessionLocal() as db:
            job = db.get(IngestionJob, job_id)
            pages = db.scalars(select(ExtractionPage).where(ExtractionPage.run_id == run.id)).all()
            if job.status != "ready" or len(pages) != 1 or pages[0].artifact_key != key:
                raise RuntimeError("Restart duplicated or failed to reuse the page checkpoint")
            if ingestion_jobs.owns(db, job_id, old_token) is not None:
                raise RuntimeError("Stale worker retained ownership")
            db.rollback()
        print("test_tag=", tag, "book_id=", book_id,
              "checkpoint_pages=1", "reused=1", "stale_worker_fenced=1", "status=ready")
        print("PASS: Neon Dev checkpoint crash/restart; artifacts intentionally retained")


if __name__ == "__main__":
    main()
