"""DOCX document-order paragraphs and tables."""

from pathlib import Path

from docx import Document
from docx.table import Table

from .archive import checked_archive, read_member
from .base import Extraction, ExtractionError, ParsedBlock


def extract(path: Path) -> Extraction:
    with checked_archive(path) as archive:
        names = {x.filename for x in archive.infolist()}
        if "word/document.xml" not in names or "[Content_Types].xml" not in names:
            raise ExtractionError("invalid_docx", "DOCX package is missing its document")
        read_member(archive, "word/document.xml")
        if any(name.lower().endswith("vbaproject.bin") for name in names):
            raise ExtractionError("macro_unsupported", "Macro-enabled documents are unsupported")
    try:
        document = Document(path)
    except Exception as exc:
        raise ExtractionError("invalid_docx", "DOCX cannot be parsed") from exc
    blocks = []
    warnings = []
    for index, item in enumerate(document.iter_inner_content()):
        if isinstance(item, Table):
            for row_number, row in enumerate(item.rows):
                for cell_number, cell in enumerate(row.cells):
                    for paragraph_number, paragraph in enumerate(cell.paragraphs):
                        text = paragraph.text.strip()
                        if text:
                            blocks.append(ParsedBlock(text, "table_text",
                                {"format": "docx", "body": index, "row": row_number,
                                 "cell": cell_number, "paragraph": paragraph_number},
                                {"style": paragraph.style.name if paragraph.style else None}))
            continue
        text = item.text.strip()
        if not text:
            continue
        style = item.style.name if item.style else ""
        heading = style.lower().startswith("heading")
        level = int(style.split()[-1]) if heading and style.split()[-1].isdigit() else None
        blocks.append(ParsedBlock(text, "heading" if heading else "paragraph",
            {"format": "docx", "body": index},
            {"style": style, "heading_level": level,
             "emphasis": any(run.bold or run.italic for run in item.runs)}))
    if not blocks:
        raise ExtractionError("empty_document", "DOCX has no extractable text")
    return Extraction(blocks, len(list(document.iter_inner_content())),
                      len(list(document.iter_inner_content())), warnings)
