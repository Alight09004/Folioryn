"""A source candidate cannot be approved past a known integrity gap."""

import json
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models import (Book, ExtractionPage, ExtractionReviewDecision, ExtractionRun,
                        SourceReprocessJob, SourceVersion, User)
from app.routers.ingestion import ReviewDecision, _nontext_eligible, accept_source_review
from app.services.source_reprocessing import _review_decisions


@pytest.mark.parametrize("warning,expected", [
    ("page_extraction_unresolved_page:3", 409),
    ("unverified_image_page:3", 409),
    ("paragraph_geometry_unverified_page:3", 200),
    ("cover_ocr_requires_source_review", 200),
])
def test_candidate_review_cannot_override_missing_content(warning, expected):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    owner, book_id, version_id, reprocess_id = [str(uuid.uuid4()) for _ in range(4)]
    with factory() as db:
        db.add(User(id=owner, email=f"review-{uuid.uuid4().hex}@example.test", password_hash="x"))
        db.add(Book(id=book_id, owner_id=owner, filename="review.pdf", status="needs_review",
            storage_key="private/original.pdf", source_format="pdf", original_sha256="a" * 64,
            canonical_version="b" * 64))
        db.add(SourceVersion(id=version_id, book_id=book_id, owner_id=owner,
            canonical_version="c" * 64, original_sha256="a" * 64,
            normalized_sha256="d" * 64, normalized_storage_key="private/source.txt",
            structure_version="test", settings_hash="e" * 64, status="needs_review",
            chapter_count=2, unit_count=3, chunk_count=2,
            warnings_json=json.dumps([warning]), comparison_json="{}"))
        db.add(SourceReprocessJob(id=reprocess_id, book_id=book_id, owner_id=owner,
            original_sha256="a" * 64, status="needs_review", stage="review",
            version_id=version_id))
        db.commit()
    with factory() as db:
        db.info["owner_id"] = owner
        if expected == 409:
            with pytest.raises(HTTPException) as error:
                accept_source_review(book_id, version_id,
                    ReviewDecision(reason="I reviewed the original source"), db)
            assert error.value.status_code == 409
            db.rollback()
            assert db.get(SourceVersion, version_id).status == "needs_review"
        else:
            result = accept_source_review(book_id, version_id,
                ReviewDecision(reason="I reviewed the source page"), db)
            assert result["status"] == "prepared"
    engine.dispose()


def test_review_decision_follows_exact_artifact_across_recovery_runs():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    owner, book_id, job_id, run_id = [str(uuid.uuid4()) for _ in range(4)]
    from app.models import IngestionJob
    with factory() as db:
        db.add(User(id=owner, email=f"review-{uuid.uuid4().hex}@example.test", password_hash="x"))
        db.add(Book(id=book_id, owner_id=owner, filename="review.pdf", status="needs_review",
            storage_key="private/original.pdf", source_format="pdf", original_sha256="a" * 64,
            canonical_version="b" * 64))
        db.add(IngestionJob(id=job_id, book_id=book_id, request_key=str(uuid.uuid4()),
            source_format="pdf", status="needs_review", stage="index",
            canonical_version="b" * 64, original_sha256="a" * 64))
        db.flush()
        db.add(ExtractionRun(id=run_id, job_id=job_id, book_id=book_id,
            owner_id=owner, source_sha256="a" * 64, engine_version="old",
            config_hash="c" * 64, status="pages_complete", expected_pages=1))
        db.add(ExtractionReviewDecision(id=str(uuid.uuid4()), run_id=run_id,
            owner_id=owner, page_number=1, artifact_sha256="d" * 64,
            corrected_key="private/correction.json", corrected_sha256="e" * 64,
            reason="Read against the scan"))
        db.commit()
        decisions = _review_decisions(db, db.get(Book, book_id))
        assert (1, "d" * 64) in decisions
        assert (1, "f" * 64) not in decisions
    engine.dispose()


def test_nontext_decision_rejects_readable_narrative_and_first_cover():
    page = ExtractionPage(page_number=73, method="uncertain", confidence=44,
                          needs_review=1, artifact_key="private", artifact_sha256="a" * 64,
                          run_id=str(uuid.uuid4()))
    assert not _nontext_eligible(page, {"candidates": [{"text":
        "a great thistle, to keep herself from being run over, and the puppy made another rush at the other side"}]}, 216)
    page.page_number = 10
    assert _nontext_eligible(page, {"blocks": [], "candidates": []}, 216)
    page.page_number = 214
    assert _nontext_eligible(page, {"blocks": [{"text": "m\n\"^�XA\n'�-:' .. . ...\ninP"}]}, 216)
    page.method, page.page_number, page.confidence = "ocr", 1, 18
    assert not _nontext_eligible(page, {"blocks": [{"text": "a Sy"}]}, 216)
    page.page_number = 216
    assert _nontext_eligible(page, {"blocks": [{"text": "�ve"}]}, 216)
