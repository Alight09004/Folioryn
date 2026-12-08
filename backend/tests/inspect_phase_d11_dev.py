"""Read-only inventory for uniquely identified D1.1 Dev test data."""

import argparse
import json
from pathlib import Path
import sys

from dotenv import load_dotenv
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
load_dotenv(Path(__file__).resolve().parents[1] / ".env")
from smoke_phase_d11_dev import guard
from app.core.database import SessionLocal
from app.models import Book, Chapter, ExtractionPage, ExtractionRun, IngestionJob, RetrievalChunk, SourceUnit
from app.services import local_storage
from app.services.ingestion_index import verify_ids
from app.services.retrieval import COLLECTION, get_qdrant_client, release_qdrant_client
from qdrant_client import models


def main():
    guard()
    parser = argparse.ArgumentParser()
    parser.add_argument("job_id")
    parser.add_argument("--verify-vectors", action="store_true")
    args = parser.parse_args()
    with SessionLocal() as db:
        job = db.get(IngestionJob, args.job_id)
        if not job:
            raise SystemExit("Unknown Dev job")
        book = db.get(Book, job.book_id)
        runs = db.scalars(select(ExtractionRun).where(ExtractionRun.job_id == job.id)).all()
        pages = db.scalars(select(ExtractionPage).where(ExtractionPage.run_id == runs[-1].id)
                           .order_by(ExtractionPage.page_number)).all() if runs else []
        chunks = db.scalars(select(RetrievalChunk).where(RetrievalChunk.book_id == book.id)
                            .order_by(RetrievalChunk.ordinal)).all()
        chapters = db.scalars(select(Chapter).where(Chapter.book_id == book.id)).all()
        units = db.scalars(select(SourceUnit).join(Chapter).where(Chapter.book_id == book.id)).all()
        output = {"job_id": job.id, "book_id": book.id, "owner_id": book.owner_id,
            "status": job.status, "stage": job.stage, "error_code": job.error_code,
            "processed_pages": job.processed_sections, "expected_pages": job.expected_sections,
            "page_records": len(pages), "page_methods": {method: sum(p.method == method for p in pages)
                               for method in {p.method for p in pages}},
            "page_artifact_bytes": sum(len(local_storage.read_bytes(p.artifact_key)) for p in pages),
            "chunks": len(chunks), "indexed_chunks": job.indexed_chunks,
            "expected_chunks": job.expected_chunks, "source_characters": book.character_count,
            "job_wall_seconds": round((job.updated_at - job.created_at).total_seconds(), 2)
                                if job.updated_at and job.created_at else None,
            "chapters": len(chapters), "source_units": len(units),
            "chunk_sample_pages": [json.loads(chunks[index].locator_json).get("source", {}).get("page")
                                   for index in sorted({0, len(chunks) // 2, len(chunks) - 1})]
                                   if chunks else [],
            "first_page": pages[0].page_number if pages else None,
            "middle_page": pages[len(pages) // 2].page_number if pages else None,
            "last_page": pages[-1].page_number if pages else None,
            "lease_owner_pid": (job.lease_owner or "").split(":")[1] if job.lease_owner and
                               len(job.lease_owner.split(":")) >= 2 else None}
        if args.verify_vectors and job.status == "ready":
            for start in range(0, len(chunks), 64):
                verify_ids([chunk.id for chunk in chunks[start:start + 64]])
            try:
                actual = get_qdrant_client().count(collection_name=COLLECTION,
                    count_filter=models.Filter(must=[
                        models.FieldCondition(key="book_id", match=models.MatchValue(value=book.id)),
                        models.FieldCondition(key="owner_id", match=models.MatchValue(value=book.owner_id))]),
                    exact=True).count
            finally:
                release_qdrant_client()
            output["qdrant_point_count"] = actual
            output["qdrant_unique_complete"] = actual == len(chunks)
        print(json.dumps(output), flush=True)


if __name__ == "__main__":
    main()
