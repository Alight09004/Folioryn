import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import advanced_layout


def test_optional_layout_requires_explicit_runtime(monkeypatch, tmp_path):
    monkeypatch.delenv("DOCUMENT_LAYOUT_PYTHON", raising=False)
    with pytest.raises(advanced_layout.LayoutUnavailable):
        advanced_layout.analyze_page(tmp_path / "book.pdf", 1)


def test_adapter_checks_page_identity_and_surya_flag(monkeypatch, tmp_path):
    executable = tmp_path / "python.exe"
    executable.write_bytes(b"")
    monkeypatch.setenv("DOCUMENT_LAYOUT_PYTHON", str(executable))
    monkeypatch.delenv("DOCUMENT_SURYA_ENABLED", raising=False)
    with pytest.raises(advanced_layout.LayoutUnavailable):
        advanced_layout.analyze_page(tmp_path / "book.pdf", 1, "surya")
    monkeypatch.setattr(advanced_layout.subprocess, "run", lambda *_, **__: SimpleNamespace(
        returncode=0, stdout=json.dumps({"engine": "docling", "page": 47,
            "regions": [{"label": "section_header", "text": "CHAPTER III."}]})))
    assert advanced_layout.analyze_page(tmp_path / "book.pdf", 47)["regions"][0]["label"] == "section_header"
    with pytest.raises(advanced_layout.LayoutUnavailable):
        advanced_layout.analyze_page(tmp_path / "book.pdf", 48)
