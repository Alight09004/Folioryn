"""Deterministic OCR gates; real Tesseract pilot is reported separately."""

import subprocess
import unicodedata
import io
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw, ImageFont

from app.services import ocr_pdf
from app.services.parsers.base import ExtractionError
from d11_pdf_fixtures import font_path


def make_scanned_pdf(text: str) -> bytes:
    """One-page synthetic JPEG-backed PDF; no private book fixture."""
    from PIL import ImageDraw, ImageFont
    picture = Image.new("RGB", (1200, 1600), "white")
    font = ImageFont.truetype(font_path(), 42)
    ImageDraw.Draw(picture).multiline_text((70, 90), text, font=font, fill="black", spacing=24)
    buffer = io.BytesIO()
    picture.save(buffer, format="JPEG", quality=92)
    pixels = buffer.getvalue()
    commands = b"q 600 0 0 800 0 0 cm /Im0 Do Q"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << /XObject << /Im0 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /XObject /Subtype /Image /Width 1200 /Height 1600 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length " + str(len(pixels)).encode() + b" >>\nstream\n" + pixels + b"\nendstream",
        b"<< /Length " + str(len(commands)).encode() + b" >>\nstream\n" + commands + b"\nendstream",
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


class Page:
    width, height = 600, 800
    def __init__(self, words=(), images=(), text=""):
        self._words = list(words)
        self.images = list(images)
        self._text = text
    def extract_words(self, **_):
        return self._words
    def extract_text(self, **_):
        return self._text


IMAGE = {"x0": 0, "x1": 600, "top": 0, "bottom": 800}
SIDE_IMAGE = {"x0": 320, "x1": 600, "top": 400, "bottom": 700}
WORD = {"text": "Native", "x0": 20, "x1": 80, "top": 100, "bottom": 115}


def test_native_text_skips_ocr(monkeypatch):
    monkeypatch.setattr(ocr_pdf, "_render", lambda *_: pytest.fail("native page rendered"))
    result = ocr_pdf.extract_page(Page([WORD], text="Native source text"), None, 1)
    assert result.method == "native" and result.blocks[0].text == "Native source text"


def test_scan_has_page_provenance(monkeypatch):
    monkeypatch.setattr(ocr_pdf, "_render", lambda *_: Image.new("RGB", (600, 800)))
    monkeypatch.setattr(ocr_pdf, "_ocr", lambda *_: ("Scanned book title", 93.0))
    result = ocr_pdf.extract_page(Page(images=[IMAGE]), None, 7)
    assert result.method == "ocr" and not result.needs_review
    assert result.blocks[0].locator == {"format": "pdf", "page": 7, "extraction_method": "ocr"}


def test_synthetic_image_pdf_is_classified_for_ocr(tmp_path, monkeypatch):
    path = tmp_path / "synthetic-scanned.pdf"
    path.write_bytes(make_scanned_pdf("Mara and Ilya crossed the bridge.\nThe compass pointed north."))
    native, rendered = ocr_pdf.open_documents(path)
    try:
        assert len(native.pages) == 1 and native.pages[0].images
        monkeypatch.setattr(ocr_pdf, "_ocr", lambda *_: ("Mara and Ilya crossed the bridge.", 88.0))
        result = ocr_pdf.extract_page(native.pages[0], rendered, 1)
        assert result.method == "ocr" and result.blocks[0].locator["page"] == 1
    finally:
        native.close()
        rendered.close()


def test_hybrid_crops_image_and_requires_order_review(monkeypatch):
    image = Image.new("RGB", (600, 800))
    monkeypatch.setattr(ocr_pdf, "_render", lambda *_: image)
    sizes = []
    def recognize(crop, _):
        sizes.append(crop.size)
        return "Caption inside image", 88.0
    monkeypatch.setattr(ocr_pdf, "_ocr", recognize)
    result = ocr_pdf.extract_page(Page([WORD], [SIDE_IMAGE], "Native source text"), None, 2)
    assert sizes == [(280, 300)]
    assert result.method == "hybrid" and result.needs_review
    assert [b.locator["extraction_method"] for b in result.blocks] == ["native", "ocr"]
    assert result.blocks[1].locator["bbox"] == [320., 400., 600., 700.]


def test_conflicting_overlapping_text_layers_cannot_be_accepted_as_ready(monkeypatch):
    monkeypatch.setattr(ocr_pdf, "_render", lambda *_: Image.new("RGB", (600, 800)))
    monkeypatch.setattr(ocr_pdf, "_ocr", lambda *_: ("Different text on scanned layer", 90.0))
    result = ocr_pdf.extract_page(Page([WORD], [IMAGE], "Native text is present"), None, 5)
    assert result.method == "uncertain" and result.needs_review
    assert "overlapping_text_layers_page:5" in result.warnings


def test_repeated_scan_xobjects_do_not_duplicate_prose(monkeypatch):
    monkeypatch.setattr(ocr_pdf, "_render", lambda *_: Image.new("RGB", (600, 800)))
    monkeypatch.setattr(ocr_pdf, "_ocr", lambda *_: ("CHAPTER III. The birds assembled on the bank.", 88.0))
    page = Page([WORD], [IMAGE, IMAGE], "CHAPTER III. The birds assembled on the bank.")
    result = ocr_pdf.extract_page(page, None, 47)
    assert len(result.blocks) == 1
    assert result.method == "native" and not result.needs_review
    assert "duplicate_ocr_region_recovered_page:47" in result.warnings
    assert "overlapping_text_recovered_page:47" in result.warnings


def test_small_decorative_image_does_not_trigger_ocr(monkeypatch):
    small = {"x0": 320, "x1": 380, "top": 100, "bottom": 160}
    monkeypatch.setattr(ocr_pdf, "_render", lambda *_: pytest.fail("decorative image rendered"))
    result = ocr_pdf.extract_page(Page([WORD], [small], "Native source text"), None, 3)
    assert result.method == "native" and not result.needs_review


def test_blank_page_and_vector_only_page_are_distinguished():
    blank = ocr_pdf.extract_page(Page(), None, 8)
    assert blank.method == "blank" and not blank.needs_review
    outlined = Page()
    outlined.curves = [{} for _ in range(11)]
    uncertain = ocr_pdf.extract_page(outlined, None, 9)
    assert uncertain.method == "uncertain" and uncertain.needs_review


def test_unreliable_hidden_text_layer_uses_ocr_with_review(monkeypatch):
    monkeypatch.setattr(ocr_pdf, "_render", lambda *_: Image.new("RGB", (600, 800)))
    monkeypatch.setattr(ocr_pdf, "_ocr", lambda *_: ("Legible recovered text", 90.0))
    result = ocr_pdf.extract_page(Page([WORD], [IMAGE], "\ufffd\ufffd\ufffd 1234"), None, 4)
    assert result.method == "ocr" and result.needs_review
    assert result.blocks[0].text == "Legible recovered text"


def test_empty_or_low_confidence_scan_requires_review(monkeypatch):
    scan = Image.new("RGB", (600, 800), "white")
    ImageDraw.Draw(scan).rectangle((40, 40, 300, 90), fill="black")
    monkeypatch.setattr(ocr_pdf, "_render", lambda *_: scan.copy())
    monkeypatch.setattr(ocr_pdf, "_ocr", lambda *_: ("", None))
    result = ocr_pdf.extract_page(Page(images=[IMAGE]), None, 1)
    assert result.method == "uncertain" and result.needs_review and not result.blocks
    monkeypatch.setattr(ocr_pdf, "_ocr", lambda *_: ("Possibly damaged text", 15.0))
    result = ocr_pdf.extract_page(Page(images=[IMAGE]), None, 1)
    assert result.needs_review and "low_ocr_confidence_page:1" in result.warnings


def test_blank_scan_does_not_become_missing_narrative(monkeypatch):
    monkeypatch.setattr(ocr_pdf, "_render", lambda *_: Image.new("RGB", (600, 800), "white"))
    monkeypatch.setattr(ocr_pdf, "_ocr", lambda *_: ("", None))
    result = ocr_pdf.extract_page(Page(images=[IMAGE]), None, 8)
    assert result.method == "blank" and not result.needs_review


def test_obvious_skew_and_two_column_scans_require_review():
    font = ImageFont.truetype(font_path(), 38)
    skewed = Image.new("RGB", (1200, 1600), "white")
    for index, line in enumerate(("Mara carried the compass across the bridge.",
                                  "Ilya watched the northern lighthouse.",
                                  "The hidden map revealed the harbor.")):
        ImageDraw.Draw(skewed).text((70, 80 + index * 90), line, font=font, fill="black")
    skewed = skewed.rotate(6, expand=False, fillcolor="white")
    assert "skewed_scan_review_page:2" in ocr_pdf._scan_layout_warnings(skewed, 2)

    columns = Image.new("RGB", (1200, 1600), "white")
    for index, line in enumerate(("Mara found the map.", "Ilya crossed the sea.")):
        ImageDraw.Draw(columns).text((50, 80 + index * 90), line, font=font, fill="black")
    for index, line in enumerate(("The compass turned.", "A lantern went dark.")):
        ImageDraw.Draw(columns).text((640, 80 + index * 90), line, font=font, fill="black")
    assert "multi_column_scan_review_page:3" in ocr_pdf._scan_layout_warnings(columns, 3)


def test_tesseract_timeout_is_bounded(monkeypatch):
    monkeypatch.setattr(ocr_pdf.subprocess, "run", lambda *_, **__: (_ for _ in ()).throw(
        subprocess.TimeoutExpired("tesseract", 1)))
    with pytest.raises(ExtractionError) as exc:
        ocr_pdf._ocr(Image.new("RGB", (50, 50)), "eng")
    assert exc.value.code == "ocr_timeout"


def test_tesseract_output_is_spooled_and_checked_before_heap_read(monkeypatch):
    def oversized(*args, **kwargs):
        assert isinstance(args[0], list) and kwargs["shell"] is False
        assert kwargs["stdout"] is not subprocess.PIPE
        kwargs["stdout"].write(b"x" * (16 * 1024 * 1024 + 1))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(ocr_pdf.subprocess, "run", oversized)
    with pytest.raises(ExtractionError) as exc:
        ocr_pdf._ocr(Image.new("RGB", (50, 50)), "eng")
    assert exc.value.code == "resource_limit"


def test_vietnamese_composed_and_decomposed_source_fidelity():
    original = "Tr\u01b0\u1eddng Nguy\u1ec5n v\u00e0 chi\u1ebfc thuy\u1ec1n"
    decomposed = unicodedata.normalize("NFD", original)
    from app.services.normalization import build
    from app.services.parsers.base import Extraction, ParsedBlock
    canon = build("ocr-unicode", "a" * 64, Extraction([ParsedBlock(decomposed, "paragraph", {"page": 1})], 1, 1),
                  pipeline_version="d1-ocr-v1")
    assert canon.text == original and unicodedata.is_normalized("NFC", canon.text)


def test_ocr_transcription_fingerprint_changes_source_ids_without_changing_legacy_ids():
    from app.services.normalization import build
    from app.services.parsers.base import Extraction, ParsedBlock

    block = ParsedBlock("Mara reads the compass.", "paragraph", {"format": "pdf", "page": 1})
    common = ("book-1", "a" * 64)
    old = build(*common, Extraction([block], 1, 1), pipeline_version="d1-ocr-v1")
    same_legacy = build(*common, Extraction([block], 1, 1), pipeline_version="d1-ocr-v1")
    first = build(*common, Extraction([block], 1, 1, pipeline_fingerprint="b" * 64),
                  pipeline_version="d1-ocr-v1")
    second = build(*common, Extraction([block], 1, 1, pipeline_fingerprint="c" * 64),
                   pipeline_version="d1-ocr-v1")
    assert old.version == same_legacy.version
    assert first.version != second.version != old.version
    assert first.units[0]["id"] != second.units[0]["id"]


def test_ocr_citation_and_translation_units_do_not_cross_pdf_page_boundaries():
    from app.services.normalization import build
    from app.services.parsers.base import Extraction, ParsedBlock

    blocks = [ParsedBlock(f"Page {page} " + "compass harbor lantern " * 15,
                          "paragraph", {"format": "pdf", "page": page,
                                        "extraction_method": "ocr"}) for page in (1, 2, 3)]
    result = build("book-page-citations", "a" * 64,
                   Extraction(blocks, 3, 3, pipeline_fingerprint="b" * 64),
                   pipeline_version="d1-ocr-v1")
    assert [c["locator"]["page"] for c in result.chunks] == [1, 2, 3]
    assert [u["locator"]["page"] for u in result.units] == [1, 2, 3]
    for index, chunk in enumerate(result.chunks):
        assert f"Page {index + 1}" in result.text[chunk["start"]:chunk["end"]]
        assert f"Page {index + 2}" not in result.text[chunk["start"]:chunk["end"]]
    assert result.chunks[0]["end"] == result.chunks[1]["start"]
    assert result.chunks[1]["end"] == result.chunks[2]["start"]


def test_existing_cross_page_citation_is_labeled_as_range_without_data_changes():
    from types import SimpleNamespace
    from app.services.citation_provenance import locator_from_blocks

    blocks = [SimpleNamespace(source_start=0, source_end=100,
               locator_json='{"format":"pdf","page":117}'),
              SimpleNamespace(source_start=102, source_end=200,
               locator_json='{"format":"pdf","page":118}')]
    original = {"format": "pdf", "page": 117}
    ranged = locator_from_blocks(blocks, 80, 150, original)
    assert ranged == {"format": "pdf", "page_start": 117,
                      "page_end": 118, "location_precision": "page_range"}
    assert original == {"format": "pdf", "page": 117}
    assert locator_from_blocks(blocks, 20, 80, original) == original


def test_existing_citation_range_uses_persisted_block_rows():
    import uuid
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.core.database import Base
    from app.models import Book, DocumentBlock
    from app.services.citation_provenance import locator_for_span

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    book_id = str(uuid.uuid4())
    version = "a" * 64
    with Session(engine) as db:
        db.add(Book(id=book_id, filename="synthetic.pdf", title="Synthetic",
                    storage_key="test/synthetic.pdf", size_bytes=123, status="ready"))
        db.flush()
        for ordinal, page, start, end in ((1, 7, 0, 100), (2, 8, 102, 200)):
            db.add(DocumentBlock(id=str(uuid.uuid4()), book_id=book_id,
                canonical_version=version, ordinal=ordinal, kind="paragraph",
                source_start=start, source_end=end, source_byte_start=start,
                source_byte_end=end, source_hash="b" * 64,
                locator_json=f'{{"format":"pdf","page":{page}}}', formatting_json="{}"))
        db.commit()
        assert locator_for_span(db, book_id, version, 80, 150,
                {"format": "pdf", "page": 7}) == {
            "format": "pdf", "page_start": 7, "page_end": 8,
            "location_precision": "page_range"}
        assert locator_for_span(db, book_id, version, 10, 80,
                {"format": "pdf", "page": 7}) == {"format": "pdf", "page": 7}
    engine.dispose()


def test_page_checkpoint_resume_and_owner_guard(tmp_path, monkeypatch):
    import hashlib
    import json
    import uuid
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.core.database import Base
    from app.models import Book, ExtractionPage, ExtractionRun, IngestionJob, User
    from app.services import ingestion_jobs
    from app.services.parsers.base import ParsedBlock

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    book_id, job_id, owner_id = (str(uuid.uuid4()) for _ in range(3))
    original = b"%PDF-synthetic-checkpoint"
    sha = hashlib.sha256(original).hexdigest()
    with factory() as db:
        db.add(User(id=owner_id, email="ocr-owner@example.test", password_hash="test"))
        db.add(Book(id=book_id, owner_id=owner_id, filename="ocr.pdf", title="OCR",
                    storage_key=f"users/{owner_id}/books/{book_id}/original.pdf",
                    size_bytes=len(original), status="processing", source_format="pdf",
                    original_sha256=sha))
        db.add(IngestionJob(id=job_id, book_id=book_id, request_key=str(uuid.uuid4()),
                    source_format="pdf", original_sha256=sha, canonical_version="0" * 64,
                    status="ocr_required", stage="parse", desired_state="run", lease_generation=0,
                    attempts=1, max_attempts=3, expected_sections=2, processed_sections=0,
                    expected_chunks=0, indexed_chunks=0, extracted_characters=0,
                    warning_count=0, warnings_json="[]"))
        db.commit()
    with factory() as db:
        with pytest.raises(ValueError):
            ingestion_jobs.retry_ocr_required(db, db.get(IngestionJob, job_id), str(uuid.uuid4()))
        ingestion_jobs.retry_ocr_required(db, db.get(IngestionJob, job_id), owner_id)
    claimed = ingestion_jobs.claim(factory, "ocr-worker")
    assert claimed and claimed[0] == job_id
    token = claimed[1]
    path = tmp_path / "source.pdf"
    path.write_bytes(original)
    class FakePage:
        def extract_text(self):
            return "Native source language sample. " * 8
        def close(self):
            pass
    class FakeDocument:
        def __init__(self):
            self.pages = [FakePage(), FakePage()]
        def __len__(self):
            return 2
        def close(self):
            pass
    monkeypatch.setattr(ocr_pdf, "open_documents", lambda _: (FakeDocument(), FakeDocument()))
    from app.services import document_structure
    monkeypatch.setattr(document_structure, "pdf_outline", lambda _: ([], []))
    monkeypatch.setattr(document_structure, "pdf_paragraph_breaks", lambda _: {})
    objects = {}
    monkeypatch.setattr(ingestion_jobs, "upload_stream", lambda stream, key, _, digest: objects.setdefault(key, stream.read()))
    monkeypatch.setattr(ingestion_jobs, "object_sha256", lambda key: hashlib.sha256(objects[key]).hexdigest())
    monkeypatch.setattr(ingestion_jobs, "download_limited", lambda key, _: objects[key])
    seen = []
    def extract(_, __, page_number, ___):
        seen.append(page_number)
        if page_number == 2 and seen.count(2) == 1:
            raise ExtractionError("ocr_timeout", "Synthetic timeout")
        return ocr_pdf.PageResult([ParsedBlock(f"Page {page_number} source", "paragraph",
                                   {"format": "pdf", "page": page_number})], "ocr", 90., [])
    monkeypatch.setattr(ocr_pdf, "extract_page", extract)
    with pytest.raises(ExtractionError):
        ingestion_jobs._pdf_checkpointed(factory, job_id, token, path, book_id, owner_id, sha)
    with factory() as db:
        run = db.scalar(select(ExtractionRun).where(ExtractionRun.job_id == job_id))
        assert [p.page_number for p in db.scalars(select(ExtractionPage).where(
            ExtractionPage.run_id == run.id)).all()] == [1]
    recovered = ingestion_jobs._pdf_checkpointed(factory, job_id, token, path, book_id, owner_id, sha)
    assert seen == [1, 2, 2] and recovered.expected_sections == recovered.processed_sections == 2
    assert [b.locator["page"] for b in recovered.blocks] == [1, 2]
    with factory() as db:
        assert len(db.scalars(select(ExtractionPage)).all()) == 2
        job = db.get(IngestionJob, job_id)
        job.lease_token = str(uuid.uuid4())
        db.commit()
    with pytest.raises(RuntimeError, match="lease was lost"):
        ingestion_jobs._pdf_checkpointed(factory, job_id, token, path, book_id, owner_id, sha)
    engine.dispose()


def test_0008_additive_migration_preserves_legacy_rows():
    import importlib.util
    from pathlib import Path
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    engine = sa.create_engine("sqlite://")
    meta = sa.MetaData()
    users = sa.Table("users", meta, sa.Column("id", sa.String(36), primary_key=True))
    books = sa.Table("books", meta, sa.Column("id", sa.String(36), primary_key=True),
                     sa.Column("owner_id", sa.String(36)))
    jobs = sa.Table("ingestion_jobs", meta, sa.Column("id", sa.String(36), primary_key=True),
                    sa.Column("book_id", sa.String(36)))
    meta.create_all(engine)
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0008_page_extraction.py"
    spec = importlib.util.spec_from_file_location("d11_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == "0007_private_workspace"
    with engine.begin() as conn:
        conn.execute(users.insert().values(id="u"))
        conn.execute(books.insert().values(id="b", owner_id="u"))
        conn.execute(jobs.insert().values(id="j", book_id="b"))
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
        conn.execute(sa.text("INSERT INTO extraction_runs (id, job_id, book_id, owner_id, source_sha256, engine_version, config_hash, status, expected_pages) VALUES ('r','j','b','u',:sha,'engine',:sha,'processing',2)"), {"sha": "a" * 64})
        conn.execute(sa.text("INSERT INTO extraction_pages (id, run_id, page_number, method, artifact_key, artifact_sha256) VALUES ('p','r',1,'ocr','private/artifact',:sha)"), {"sha": "b" * 64})
        with pytest.raises(sa.exc.IntegrityError):
            conn.execute(sa.text("INSERT INTO extraction_pages (id, run_id, page_number, method, artifact_key, artifact_sha256) VALUES ('p2','r',1,'ocr','private/artifact2',:sha)"), {"sha": "b" * 64})
        assert conn.execute(sa.select(books.c.id)).scalar_one() == "b"
        assert conn.execute(sa.select(jobs.c.id)).scalar_one() == "j"
    engine.dispose()
