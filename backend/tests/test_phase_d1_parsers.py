"""Synthetic format fixtures; no paid provider or production resource access."""

import io
import json
import struct
import zipfile
from pathlib import Path

import pytest
from docx import Document

from app.services.normalization import build
from app.services.parsers.base import ExtractionError, sniff
from app.services.parsers.txt import extract as txt_extract
from app.services.parsers.epub import extract as epub_extract
from app.services.parsers.docx import extract as docx_extract
from app.services.parsers.pdf import extract as pdf_extract
from app.services.parsers.archive import checked_archive


def epub_file(path: Path, *, broken=False, traversal=False, fixed=False):
    container = b'''<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/book.opf"/></rootfiles></container>'''
    package = ('''<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
        <metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:language>en</dc:language>'''
        + ('<meta property="rendition:layout">pre-paginated</meta>' if fixed else '') +
        '''</metadata><manifest><item id="a" href="later.xhtml" media-type="application/xhtml+xml"/>
        <item id="b" href="first.xhtml" media-type="application/xhtml+xml"/></manifest>
        <spine><itemref idref="b"/><itemref idref="a"/></spine></package>''')
    first = b'<html xmlns="http://www.w3.org/1999/xhtml"><body><h1 id="one">Chapter 1</h1><p>Mara spoke to Ilya.</p></body></html>'
    later = b'<html xmlns="http://www.w3.org/1999/xhtml"><body><h1 id="two">Chapter 2</h1><p>Ilya knew the truth.</p></body></html>'
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("META-INF/container.xml", container)
        z.writestr("OEBPS/book.opf", package)
        z.writestr("OEBPS/first.xhtml", first if not broken else b"<html><body>")
        z.writestr("OEBPS/later.xhtml", later)
        if traversal:
            z.writestr("../escape.txt", "unsafe")


def simple_pdf(path: Path, pages: list[str]):
    """Small licensed-by-construction text PDF, no rendering dependency."""
    objects = []
    def add(content):
        objects.append(content)
        return len(objects)
    catalog = add("<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{4 + i * 2} 0 R" for i in range(len(pages)))
    add(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>")
    add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for index, text in enumerate(pages):
        page_id = 4 + index * 2
        stream_id = page_id + 1
        add(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << /Font << /F1 3 0 R >> >> /Contents {stream_id} 0 R >>")
        safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 50 700 Td ({safe}) Tj ET".encode()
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
    path.write_bytes(data)


def test_txt_utf8_utf16_and_deterministic_spans(tmp_path):
    for name, raw in (("utf8", "Chapter 1\n\nMara spoke.\n\nChapter 2\n\nIlya replied.".encode()),
                      ("utf16", "Chapter 1\n\nMara spoke.\n\nChapter 2\n\nIlya replied.".encode("utf-16"))):
        path = tmp_path / f"{name}.txt"
        path.write_bytes(raw)
        parsed = txt_extract(path)
        first = build("book-test", "a" * 64, parsed)
        again = build("book-test", "a" * 64, parsed)
        assert first == again
        assert len(first.chapters) == 2
        assert all(first.text[u["start"]:u["end"]].strip() for u in first.units)
        assert first.text.startswith("Chapter 1")
    (tmp_path / "bad.txt").write_bytes(b"\xff\x01\xff")
    with pytest.raises(ExtractionError) as exc:
        txt_extract(tmp_path / "bad.txt")
    assert exc.value.code == "invalid_encoding"


def test_epub_spine_order_and_anchors(tmp_path):
    path = tmp_path / "book.epub"
    epub_file(path)
    parsed = epub_extract(path)
    canonical = build("book-test", "b" * 64, parsed)
    assert [b.text for b in parsed.blocks if b.kind == "heading"] == ["Chapter 1", "Chapter 2"]
    assert canonical.text.index("Mara") < canonical.text.index("truth")
    assert parsed.blocks[0].locator["spine"] == 0
    assert parsed.blocks[0].locator["element_id"] == "one"
    assert "page" not in json.dumps(parsed.blocks[0].locator)


@pytest.mark.parametrize("kind,code", [("broken", "invalid_epub"), ("traversal", "unsafe_archive"),
                                       ("fixed", "fixed_layout_unsupported")])
def test_epub_rejections(tmp_path, kind, code):
    path = tmp_path / "book.epub"
    epub_file(path, **{kind: True})
    with pytest.raises(ExtractionError) as exc:
        epub_extract(path)
    assert exc.value.code == code


def test_archive_expansion_limit(tmp_path):
    path = tmp_path / "bomb.epub"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("huge.xhtml", "A" * 1_000_000)
    with pytest.raises(ExtractionError) as exc:
        checked_archive(path)
    assert exc.value.code == "resource_limit"


def test_malformed_docx_and_encrypted_pdf_rejected(tmp_path, monkeypatch):
    path = tmp_path / "broken.docx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("unrelated.txt", "hello")
    with pytest.raises(ExtractionError) as exc:
        docx_extract(path)
    assert exc.value.code == "invalid_docx"
    from app.services.parsers import pdf as pdf_module
    def encrypted(_):
        raise ValueError("password required")
    monkeypatch.setattr(pdf_module.pdfplumber, "open", encrypted)
    with pytest.raises(ExtractionError) as exc:
        pdf_extract(tmp_path / "private.pdf")
    assert exc.value.code == "encrypted_document"


def test_docx_paragraph_heading_table_order(tmp_path):
    path = tmp_path / "book.docx"
    document = Document()
    document.add_heading("Chapter 1", level=1)
    document.add_paragraph("Mara asked a question.")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Ilya"
    table.cell(0, 1).text = "Captain"
    document.add_paragraph("They left together.")
    document.save(path)
    parsed = docx_extract(path)
    texts = [b.text for b in parsed.blocks]
    assert texts.index("Mara asked a question.") < texts.index("Ilya") < texts.index("They left together.")
    assert parsed.blocks[0].kind == "heading"
    assert any(b.kind == "table_text" for b in parsed.blocks)


def test_text_pdf_page_anchor_and_blank_page(tmp_path):
    path = tmp_path / "book.pdf"
    simple_pdf(path, ["Mara met Ilya.", "", "Ilya knew the truth."])
    parsed = pdf_extract(path)
    assert parsed.expected_sections == parsed.processed_sections == 3
    assert [b.locator["page"] for b in parsed.blocks] == [1, 3]
    assert "blank_page:2" in parsed.warnings
    assert not parsed.needs_review


def test_pdf_page_ceiling(tmp_path):
    path = tmp_path / "book.pdf"
    simple_pdf(path, ["Page one", "Page two"])
    with pytest.raises(ExtractionError) as exc:
        pdf_extract(path, max_pages=1)
    assert exc.value.code == "resource_limit"


def test_pdf_scan_and_two_column_warning(tmp_path, monkeypatch):
    from app.services.parsers import pdf as pdf_module
    class FakePage:
        width = 600
        images = []
        def __init__(self, words, images=None):
            self.words = words
            self.images = images or []
        def extract_words(self, **kwargs):
            return self.words
        def close(self):
            pass
    class FakePDF:
        def __init__(self, pages):
            self.pages = pages
        def close(self):
            pass
    path = tmp_path / "synthetic.pdf"
    path.write_bytes(b"%PDF-synthetic")
    monkeypatch.setattr(pdf_module.pdfplumber, "open",
                        lambda path: FakePDF([FakePage([], images=[{"x0": 0}])]))
    with pytest.raises(ExtractionError) as exc:
        pdf_extract(path)
    assert exc.value.code == "ocr_required"
    left = [{"text": f"left{i}", "x0": 40, "x1": 100, "top": i * 20,
             "bottom": i * 20 + 10} for i in range(6)]
    right = [{"text": f"right{i}", "x0": 350, "x1": 430, "top": i * 20,
              "bottom": i * 20 + 10} for i in range(6)]
    monkeypatch.setattr(pdf_module.pdfplumber, "open",
                        lambda path: FakePDF([FakePage(left + right)]))
    parsed = pdf_extract(path)
    assert "two_column_layout_page:1" in parsed.warnings
    joined = " ".join(block.text for block in parsed.blocks)
    assert joined.index("left5") < joined.index("right0")


def test_pdf_mixed_scan_never_silently_ready(tmp_path, monkeypatch):
    from app.services.parsers import pdf as pdf_module

    class Page:
        width, height = 600, 800
        def __init__(self, image_fraction):
            self.images = [{"x0": 0, "x1": 600, "top": 0,
                            "bottom": 800 * image_fraction}]
        def extract_words(self, **kwargs):
            return [{"text": "Header", "x0": 20, "x1": 60, "top": 10, "bottom": 20}]
        def close(self):
            pass

    class PDF:
        def __init__(self, fraction):
            self.pages = [Page(fraction)]
        def close(self):
            pass

    path = tmp_path / "mixed.pdf"
    path.write_bytes(b"%PDF-synthetic")
    monkeypatch.setattr(pdf_module.pdfplumber, "open", lambda _: PDF(0.95))
    with pytest.raises(ExtractionError) as exc:
        pdf_extract(path)
    assert exc.value.code == "ocr_required"
    monkeypatch.setattr(pdf_module.pdfplumber, "open", lambda _: PDF(0.40))
    result = pdf_extract(path)
    assert result.needs_review
    assert "mixed_image_text_review_page:1" in result.warnings


def test_long_text_has_no_fixed_chunk_truncation(tmp_path):
    path = tmp_path / "long.txt"
    path.write_text("Chapter 1\n\n" + ("Mara and Ilya speak at the harbor.\n\n" * 2000), encoding="utf-8")
    canonical = build("book-test", "c" * 64, txt_extract(path))
    assert len(canonical.chunks) > 50
    assert canonical.chunks[0]["start"] == 0
    assert canonical.chunks[-1]["end"] == len(canonical.text)
    assert canonical.text[canonical.chunks[len(canonical.chunks) // 2]["start"]:].strip()
