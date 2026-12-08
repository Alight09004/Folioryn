"""Real local Qdrant storage, isolated per test; R2 and embeddings are faked."""

from sqlalchemy import select
from qdrant_client import QdrantClient, models

from app.models import IngestionJob
from app.services import ingestion_index, ingestion_jobs
from app.services.retrieval import COLLECTION
from app.services import retrieval
from test_phase_d1_worker import isolated, progress_until_done, queue_book


def test_isolated_local_qdrant_replay_has_no_duplicate_points(isolated, tmp_path, monkeypatch):
    factory, r2, _ = isolated
    client = QdrantClient(path=str(tmp_path / "vectors"))
    client.create_collection(COLLECTION, vectors_config=models.VectorParams(
        size=384, distance=models.Distance.COSINE))
    monkeypatch.setattr(ingestion_index, "get_qdrant_client", lambda: client)
    monkeypatch.setattr(ingestion_index, "ensure_collection", lambda: None)
    monkeypatch.setattr(ingestion_index, "embed_texts", lambda texts: [[0.1] * 384 for _ in texts])
    source = "\n\n".join(f"Chapter {n}\n\n" + "Mara and Ilya crossed the bridge. " * 35
                           for n in range(1, 80))
    _, job_id = queue_book(factory, r2, source)
    assert progress_until_done(factory, job_id) == "ready"
    with factory() as db:
        job = db.get(IngestionJob, job_id)
        assert job.expected_chunks > 50
        count = client.count(COLLECTION, exact=True).count
        assert count == job.expected_chunks
        job.status, job.stage, job.indexed_chunks = "queued", "index", 0
        db.commit()
    assert progress_until_done(factory, job_id) == "ready"
    assert client.count(COLLECTION, exact=True).count == count
    client.close()


def test_qdrant_path_can_be_isolated_per_environment(tmp_path, monkeypatch):
    location = tmp_path / "private-vectors"
    monkeypatch.setattr(retrieval, "QDRANT_PATH", location)
    monkeypatch.setattr(retrieval, "_qdrant_client", None)
    client = retrieval.get_qdrant_client()
    assert location.is_dir()
    client.close()
    monkeypatch.setattr(retrieval, "_qdrant_client", None)


def test_search_releases_embedded_qdrant_lock_for_worker(tmp_path, monkeypatch):
    location = tmp_path / "shared-vectors"
    monkeypatch.setattr(retrieval, "QDRANT_PATH", location)
    monkeypatch.setattr(retrieval, "_qdrant_client", None)
    monkeypatch.setattr(retrieval, "_owned_client", None)
    monkeypatch.setattr(retrieval, "embed_texts", lambda texts: [[0.1] * 384 for _ in texts])
    retrieval.ensure_collection()
    retrieval.release_qdrant_client()
    assert retrieval.search_book("silver compass", owner_id="test-owner") == []
    other_process_client = QdrantClient(path=str(location))
    try:
        assert other_process_client.collection_exists(COLLECTION)
    finally:
        other_process_client.close()
