"""UTF-8 and BOM-declared UTF-16 TXT extraction."""

import re
from pathlib import Path

from .base import Extraction, ExtractionError, ParsedBlock

HEADING = re.compile(r"(?i)^\s*(?:chapter|chương)\s+(?:\d+|[ivxlcdm]+)\b")


def extract(path: Path) -> Extraction:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    else:
        encoding = "utf-8-sig"
    try:
        text = raw.decode(encoding)
    except UnicodeError as exc:
        raise ExtractionError("invalid_encoding", "TXT must be UTF-8 or BOM-declared UTF-16") from exc
    if "\x00" in text or not text.strip():
        raise ExtractionError("empty_or_binary", "TXT contains no usable text")
    blocks = []
    position = 0
    paragraph = []
    first_line = 1

    def flush():
        if paragraph:
            content = " ".join(line.strip() for line in paragraph).strip()
            if content:
                blocks.append(ParsedBlock(content, "paragraph", {"format": "txt", "line": first_line}))
            paragraph.clear()

    for line_number, line in enumerate(text.splitlines(keepends=True), 1):
        stripped = line.strip()
        if not stripped:
            flush()
        elif HEADING.match(stripped):
            flush()
            blocks.append(ParsedBlock(stripped, "heading", {"format": "txt", "line": line_number},
                                      {"heading_level": 1}))
        elif stripped.startswith(('"', '“', '‘', '—', '–')) and paragraph:
            flush()
            first_line = line_number
            paragraph.append(stripped)
        else:
            if not paragraph:
                first_line = line_number
            paragraph.append(stripped)
        position += len(line)
    flush()
    if not blocks:
        raise ExtractionError("empty_or_binary", "TXT contains no usable text")
    return Extraction(blocks, 1, 1)
