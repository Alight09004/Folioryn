"""Opt-in synthetic 400-page PDF ingestion benchmark; no external services."""

import hashlib
import io
import json
import sys
import tempfile
import time
import tracemalloc
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models import Book, IngestionJob, Chapter, SourceUnit
from app.services import ingestion_index, ingestion_jobs, source_access
from app.services.translation_jobs import create_job

from test_phase_d1_worker import FakeR2, FakeVectors


def make_pdf(pages: int) -> bytes:
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", "", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = " ".join(f"{4 + i * 2} 0 R" for i in range(pages))
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>"
    for page in range(pages):
        stream_id = 5 + page * 2
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << /Font << /F1 3 0 R >> >> /Contents {stream_id} 0 R >>")
        lines = ["Running title Folioryn", f"Chapter {page // 20 + 1} page {page + 1}"]
        for line in range(23):
            lines.append(f"Mara asked Ilya about the harbor lamps and the old captain on night {page + 1} line {line + 1}.")
        lines.append("End of page")
        commands = [b"BT /F1 10 Tf 40 750 Td"]
        for line in lines:
            commands.append(b"0 -18 Td (" + line.encode("ascii") + b") Tj")
        commands.append(b"ET")
        stream = b"\n".join(commands)
        objects.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    data = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(data))
        body = obj.encode() if isinstance(obj, str) else obj
        data.extend(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = len(data)
    data.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        data.extend(f"{offset:010d} 00000 n \n".encode())
    data.extend(f"trailer << /Root 1 0 R /Size {len(offsets)} >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(data)


def main():
    pages = 400
    raw = make_pdf(pages)
    book_id = str(uuid.uuid4())
    key = f"books/{book_id}/original.pdf"
    original_hash = hashlib.sha256(raw).hexdigest()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    r2, vectors = FakeR2(), FakeVectors()
    r2.objects[key] = raw
    ingestion_jobs.object_sha256 = r2.head
    ingestion_jobs.download_to_file = r2.download
    ingestion_jobs.upload_stream = r2.put
    ingestion_jobs.download_limited = lambda key, max_bytes: r2.get(key)
    source_access.download_range = r2.get_range
    ingestion_index.ensure_collection = lambda: None
    ingestion_index.embed_texts = lambda texts: [[float(len(t) % 7)] * 384 for t in texts]
    ingestion_index.get_qdrant_client = lambda: vectors
    with factory() as db:
        db.add(Book(id=book_id, filename="synthetic-400-pages.pdf", storage_key=key,
                    size_bytes=len(raw), status="processing", source_format="pdf",
                    original_sha256=original_hash))
        job = IngestionJob(id=str(uuid.uuid4()), book_id=book_id, request_key=str(uuid.uuid4()),
            source_format="pdf", original_sha256=original_hash,
            canonical_version=hashlib.sha256((original_hash + ":d1-nfc-v1").encode()).hexdigest(),
            status="queued", stage="parse", desired_state="run", lease_generation=0,
            attempts=0, max_attempts=3, expected_sections=0, processed_sections=0,
            expected_chunks=0, indexed_chunks=0, extracted_characters=0,
            warning_count=0, warnings_json="[]")
        db.add(job)
        db.commit()
        job_id = job.id
    tracemalloc.start()
    start = time.perf_counter()
    steps = []
    for _ in range(8):
        with factory() as db:
            job = db.get(IngestionJob, job_id)
            if job.status in {"ready", "failed", "needs_review", "ocr_required"}:
                break
        step_start = time.perf_counter()
        ingestion_jobs.run_once(factory, "benchmark-worker")
        steps.append(round(time.perf_counter() - step_start, 2))
    elapsed = time.perf_counter() - start
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    with factory() as db:
        job = db.get(IngestionJob, job_id)
        book = db.get(Book, book_id)
        chapters = db.scalars(select(Chapter).where(Chapter.book_id == book_id)
                              .order_by(Chapter.ordinal)).all()
        units = db.scalars(select(SourceUnit).join(Chapter).where(Chapter.book_id == book_id)).all()
        first = source_access.chapter_text(book, chapters[0]) if chapters else ""
        middle = source_access.chapter_text(book, chapters[len(chapters) // 2]) if chapters else ""
        last = source_access.chapter_text(book, chapters[-1]) if chapters else ""
        canonical_text = r2.get(book.normalized_storage_key).decode("utf-8") if book.normalized_storage_key else ""
        all_page_markers = all(f"night {page} line 1" in canonical_text for page in range(1, pages + 1))
        import os
        os.environ["LLM_PROVIDER"] = "ollama"
        os.environ["LLM_MODEL"] = "d1-benchmark-model"
        translation_job = create_job(db, book_id, "Vietnamese", str(uuid.uuid4()),
            max_requests=100, max_tokens=1000000, max_cost_microusd=0,
            cost_rate_microusd_per_million=0, max_batch_units=4, max_attempts=3) if job.status == "ready" else None
        print(json.dumps({"pages": pages, "input_bytes": len(raw), "status": job.status,
            "stage": job.stage, "error_code": job.error_code, "sections": job.processed_sections,
            "characters": job.extracted_characters, "chapters": len(chapters), "units": len(units),
            "chunks": job.expected_chunks, "vectors": len(vectors.points),
            "source_samples": [bool(first), bool(middle), bool(last)],
            "all_page_markers": all_page_markers,
            "translation_job_created": bool(translation_job),
            "elapsed_seconds": round(elapsed, 2), "steps_seconds": steps,
            "peak_tracemalloc_mib": round(peak / (1024 * 1024), 2)}))
        if job.status != "ready" or job.expected_chunks != len(vectors.points) or not all_page_markers or not translation_job:
            raise SystemExit(1)
    engine.dispose()


if __name__ == "__main__":
    main()
