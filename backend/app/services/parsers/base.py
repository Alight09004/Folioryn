"""Parser-neutral blocks and explicit extraction outcomes."""

from dataclasses import dataclass, field
from pathlib import Path


class ExtractionError(Exception):
    def __init__(self, code: str, detail: str):
        self.code = code
        super().__init__(detail)


@dataclass
class ParsedBlock:
    text: str
    kind: str
    locator: dict
    formatting: dict = field(default_factory=dict)


@dataclass
class Extraction:
    blocks: list[ParsedBlock]
    expected_sections: int
    processed_sections: int
    warnings: list[str] = field(default_factory=list)
    needs_review: bool = False
    language: str | None = None
    pipeline_fingerprint: str | None = None


def sniff(path: Path, filename: str) -> str:
    extension = Path(filename).suffix.lower()
    with path.open("rb") as stream:
        head = stream.read(8)
    if extension == ".txt":
        if head.startswith((b"PK\x03\x04", b"%PDF-")):
            raise ExtractionError("format_mismatch", "File content does not match TXT extension")
        return "txt"
    if extension == ".pdf" and head.startswith(b"%PDF-"):
        return "pdf"
    if extension in {".epub", ".docx"} and head.startswith(b"PK\x03\x04"):
        return extension[1:]
    raise ExtractionError("unsupported_format", "Unsupported or mismatched file format")
