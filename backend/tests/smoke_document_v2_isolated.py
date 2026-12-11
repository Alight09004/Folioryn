"""Opt-in isolated V2 smoke: no Neon, cloud storage, or paid provider.

Run from backend: python tests/smoke_document_v2_isolated.py
Test-owned artifacts stay under ignored backend/data/document_v2_isolated_<id>.
"""

import io
import os
import secrets
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN_ROOT = ROOT / "data" / ("document_v2_isolated_" + uuid.uuid4().hex[:12])
RUN_ROOT.mkdir(parents=True)
os.environ.update({
    "DATABASE_URL": "sqlite:///" + (RUN_ROOT / "smoke.db").as_posix(),
    "STORAGE_BACKEND": "local",
    "LOCAL_STORAGE_ROOT": str(RUN_ROOT / "objects"),
    "QDRANT_PATH": str(RUN_ROOT / "qdrant"),
    "QDRANT_URL": "",
    "QDRANT_API_KEY": "",
    "AUTO_TRANSLATE_ON_INGESTION": "0",
    "PHASE_D1_PRIVATE_ENABLED": "1",
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
    "DOCUMENT_LAYOUT_ENGINE": "off",
})
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from sqlalchemy import func, select

from app.core.database import Base, SessionLocal, engine
from app.main import app
from app.models import Book, ExtractionPage, ExtractionRun, RetrievalChunk, SourceVersion, TranslationJob
from app.services.ingestion_jobs import run_once as ingest_once
from app.services.source_reprocessing import claim, process_claim
from app.services import source_reprocessing
from app.services.retrieval import COLLECTION, get_qdrant_client, release_qdrant_client


def fixture_pdf() -> bytes:
    picture = Image.new("RGB", (400, 500), "white")
    brush = ImageDraw.Draw(picture)
    brush.ellipse((65, 115, 335, 385), outline="black", width=8)
    brush.line((100, 390, 300, 80), fill="black", width=7)
    image = io.BytesIO()
    picture.save(image, format="JPEG", quality=90)
    picture.close()
    def stream(content: bytes) -> bytes:
        return b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream"
    def text_page(heading: bytes, prose: bytes) -> bytes:
        return stream(b"BT /F1 18 Tf 90 690 Td (" + heading + b") Tj "
            b"/F1 12 Tf 0 -40 Td (" + prose + b") Tj ET")
    pixels = image.getvalue()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 4 0 R 5 0 R] /Count 3 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 6 0 R >> >> /Contents 7 0 R >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 6 0 R >> >> /Contents 8 0 R >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /XObject << /Im0 9 0 R >> >> /Contents 10 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Times-Roman >>",
        text_page(b"CHAPTER I.", b"Mara carried a silver compass across the bridge to the northern lighthouse."),
        text_page(b"CHAPTER II.", b"Ilya returned to the harbor and recorded the journey in the logbook."),
        b"<< /Type /XObject /Subtype /Image /Width 400 /Height 500 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length " + str(len(pixels)).encode() + b" >>\nstream\n" + pixels + b"\nendstream",
        stream(b"q 400 0 0 500 105 135 cm /Im0 Do Q"),
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, body in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    start = len(output)
    output.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(f"trailer\n<< /Root 1 0 R /Size {len(offsets)} >>\nstartxref\n{start}\n%%EOF\n".encode())
    return bytes(output)


def checked(response, status):
    if response.status_code != status:
        raise RuntimeError(f"{response.request.url.path}: HTTP {response.status_code} {response.text[:200]}")
    return response.json()


def main() -> None:
    assert os.environ["AUTO_TRANSLATE_ON_INGESTION"] == "0"
    assert engine.url.get_backend_name() == "sqlite"
    Base.metadata.create_all(engine)
    headers = {"X-Folioryn-Request": "1", "Origin": os.getenv("FRONTEND_ORIGIN", "http://127.0.0.1:3000")}
    with TestClient(app) as client:
        checked(client.post("/auth/register", headers=headers, json={
            "email": f"document-v2-{uuid.uuid4().hex}@example.test",
            "password": "A!" + secrets.token_urlsafe(24)}), 201)
        upload = checked(client.post("/ingestion/upload", headers=headers,
            files={"file": ("isolated-v2.pdf", fixture_pdf(), "application/pdf")}), 202)
        book_id, ingest_id = upload["book_id"], upload["id"]
        for _ in range(5):
            state = checked(client.get(f"/ingestion/jobs/{ingest_id}"), 200)
            if state["status"] in {"needs_review", "ready", "failed"}:
                break
            ingest_once(SessionLocal, "document-v2-isolated", ingest_id)
        assert state["status"] == "needs_review", state
        review = checked(client.get(f"/ingestion/jobs/{ingest_id}/review"), 200)
        assert review["coverage_verified"] and not review["review_eligible"]
        page = checked(client.get(f"/ingestion/jobs/{ingest_id}/pages/3"), 200)
        assert page["nontext_eligible"] and page["needs_review"]
        checked(client.post(f"/ingestion/jobs/{ingest_id}/pages/3/corrections",
            headers=headers, json={"action": "confirm_nontext", "role": "back_matter",
                "reason": "I inspected the scan and found only an illustration."}), 201)
        old_version = checked(client.get(f"/storage/books/{book_id}"), 200)["canonical_version"]
        source_reprocessing.STRUCTURE_VERSION = "d1-structure-v3-isolated-smoke"
        reprocess = checked(client.post(f"/ingestion/books/{book_id}/reprocess", headers=headers), 202)
        reprocess_id = reprocess["id"]
        original_renew = source_reprocessing.renew
        interrupted = [False]
        def interrupt_after_two_pages(factory, job_id, token):
            with factory() as db:
                partial = db.scalar(select(ExtractionRun).where(
                    ExtractionRun.book_id == book_id,
                    ExtractionRun.engine_version == "source-recovery-v2",
                    ExtractionRun.status == "processing"))
                count = db.scalar(select(func.count(ExtractionPage.id)).where(
                    ExtractionPage.run_id == partial.id)) if partial else 0
            if count == 2 and not interrupted[0]:
                interrupted[0] = True
                raise RuntimeError("synthetic interruption after two recovery checkpoints")
            return original_renew(factory, job_id, token)
        source_reprocessing.renew = interrupt_after_two_pages
        try:
            work = claim(SessionLocal)
            assert work and work[0] == reprocess_id
            process_claim(SessionLocal, *work)
        finally:
            source_reprocessing.renew = original_renew
        assert interrupted[0]
        state = checked(client.get(f"/ingestion/books/{book_id}/reprocess/{reprocess_id}"), 200)
        assert state["status"] == "queued"
        process_claim(SessionLocal, *work)  # Stale token cannot resume the queued job.
        assert checked(client.get(f"/ingestion/books/{book_id}/reprocess/{reprocess_id}"), 200)["status"] == "queued"
        with SessionLocal() as db:
            partial = db.scalar(select(ExtractionRun).where(
                ExtractionRun.book_id == book_id,
                ExtractionRun.engine_version == "source-recovery-v2"))
            assert partial and partial.status == "processing"
            assert db.scalar(select(func.count(ExtractionPage.id)).where(
                ExtractionPage.run_id == partial.id)) == 2
            assert db.get(Book, book_id).canonical_version == old_version
        for _ in range(4):
            work = claim(SessionLocal)
            if work:
                process_claim(SessionLocal, *work)
            state = checked(client.get(f"/ingestion/books/{book_id}/reprocess/{reprocess_id}"), 200)
            if state["status"] in {"ready", "needs_review", "failed"}:
                break
        assert state["status"] == "ready", state
        with SessionLocal() as db:
            version = db.get(SourceVersion, state["version_id"])
            assert version.status == "ready"
            assert version.canonical_version != old_version
            assert version.chapter_count >= 2 and version.chunk_count >= 2
            assert db.get(Book, book_id).canonical_version == old_version
            assert not db.scalars(select(TranslationJob).where(TranslationJob.book_id == book_id)).all()
            runs = db.scalars(select(ExtractionRun).where(ExtractionRun.book_id == book_id)).all()
            assert len(runs) == 2 and all(run.expected_pages == 3 for run in runs)
            pages = db.scalars(select(ExtractionPage).where(ExtractionPage.run_id == max(
                runs, key=lambda run: run.created_at).id).order_by(ExtractionPage.page_number)).all()
            assert [page.page_number for page in pages] == [1, 2, 3]
            candidate_ids = db.scalars(select(RetrievalChunk.id).where(
                RetrievalChunk.book_id == book_id,
                RetrievalChunk.canonical_version == version.canonical_version)).all()
            try:
                points = get_qdrant_client().retrieve(COLLECTION, ids=candidate_ids,
                    with_payload=True, with_vectors=False)
                assert len(points) == version.chunk_count
                assert all(point.payload["book_id"] == book_id and
                    point.payload["owner_id"] == version.owner_id and
                    point.payload["canonical_version"] == version.canonical_version
                    for point in points)
            finally:
                release_qdrant_client()
        print({"result": "PASS", "pages": 3, "candidate_chapters": version.chapter_count,
               "candidate_chunks": version.chunk_count, "active_source_unchanged": True,
               "resume_after_two_checkpoints": True, "paid_translation_jobs": 0,
               "isolated_root": str(RUN_ROOT)})


if __name__ == "__main__":
    main()
