"""Deterministic canonical text, chapter/unit spans, and retrieval windows."""

import hashlib
import json
import re
import unicodedata
import uuid
from dataclasses import dataclass

from app.services.parsers.base import Extraction, ExtractionError
from app.services.source_language import script_profile

_RUBY_ANNOT_RE = re.compile(r"\(([\u3040-\u30ff]+)\)")


def strip_ruby_annotations(text: str) -> str:
    """Non-destructive task-specific view removing inline furigana (e.g. 漢字(かんじ) -> 漢字) for NLP/RAG."""
    return _RUBY_ANNOT_RE.sub("", text)

VERSION = "d1-nfc-v1"


def sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def stable(book_id: str, *parts: object) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "folioryn:" + book_id + ":" + ":".join(map(str, parts))))


@dataclass
class Canonical:
    text: str
    blocks: list[dict]
    chapters: list[dict]
    units: list[dict]
    chunks: list[dict]
    version: str
    digest: str


def build(book_id: str, source_hash: str, extracted: Extraction,
          max_chars: int = 10_000_000, max_unit_chars: int = 1800,
          pipeline_version: str = VERSION) -> Canonical:
    # OCR output can change when its configuration or page transcription changes.
    # Keep legacy TXT and existing D1 versions stable when no fingerprint is set.
    version = sha(source_hash + ":" + pipeline_version +
                  (":" + extracted.pipeline_fingerprint if extracted.pipeline_fingerprint else ""))
    parts = []
    blocks = []
    char_pos = byte_pos = 0
    for ordinal, block in enumerate(extracted.blocks, 1):
        content = unicodedata.normalize("NFC", block.text).strip()
        if not content:
            continue
        if parts:
            parts.append("\n\n")
            char_pos += 2
            byte_pos += 2
        start, byte_start = char_pos, byte_pos
        parts.append(content)
        char_pos += len(content)
        byte_pos += len(content.encode("utf-8"))
        if char_pos > max_chars or len(blocks) >= 100000:
            raise ExtractionError("resource_limit", "Extracted document exceeds configured text limits")
        blocks.append({"id": stable(book_id, version, "block", ordinal), "ordinal": ordinal,
            "kind": block.kind, "start": start, "end": char_pos,
            "byte_start": byte_start, "byte_end": byte_pos, "hash": sha(content),
            "locator": block.locator, "formatting": block.formatting})
    text = "".join(parts)
    if not text.strip():
        raise ExtractionError("empty_document", "Document has no normalized text")
    sp = script_profile(text[:4800])
    is_cjk_dominant = (sp["kana"] + sp["hangul"] + sp["han"]) >= 100 and (
        (sp["kana"] + sp["hangul"] + sp["han"]) > sp["latin"]
    )
    effective_unit_chars = min(max_unit_chars, 900) if is_cjk_dominant else max_unit_chars
    effective_chunk_chars = 500 if is_cjk_dominant else 900
    effective_overlap = 80 if is_cjk_dominant else 120
    chapters = []
    structure_aware = pipeline_version.startswith("d1-structure-")
    for block_index, block in enumerate(blocks):
        # The structure-aware pipeline never turns a processing size into an
        # authorial chapter. Older versions keep their historical IDs.
        next_block = blocks[block_index + 1] if block_index + 1 < len(blocks) else None
        label_before_heading = (structure_aware and block["kind"] == "page_label" and
            next_block is not None and next_block["kind"] == "heading" and
            block["locator"].get("page") == next_block["locator"].get("page"))
        prior_block = blocks[block_index - 1] if block_index else None
        heading_after_label = (structure_aware and block["kind"] == "heading" and
            prior_block is not None and prior_block["kind"] == "page_label" and
            prior_block["locator"].get("page") == block["locator"].get("page"))
        if not chapters or block["kind"] == "heading" and chapters[-1]["blocks"] and not heading_after_label or (
            not structure_aware and block["end"] - chapters[-1]["start"] > 30000 and chapters[-1]["blocks"]) or (
            label_before_heading and chapters[-1]["blocks"]):
            chapters.append({"ordinal": len(chapters) + 1, "start": block["start"],
                "end": block["end"], "byte_start": block["byte_start"],
                "byte_end": block["byte_end"], "title": "", "blocks": []})
        current = chapters[-1]
        current["blocks"].append(block)
        current["end"] = block["end"]
        current["byte_end"] = block["byte_end"]
        if block["kind"] == "heading" and not current["title"]:
            current["title"] = " ".join(text[block["start"]:block["end"]].split())[:255]
    units = []
    chunks = []
    for chapter in chapters:
        chapter["title"] = chapter["title"] or f"Section {chapter['ordinal']}"
        structural = next((b for b in chapter["blocks"] if b["kind"] == "heading"), chapter["blocks"][0])
        chapter["role"] = structural["formatting"].get("role", "main")
        chapter["structure_confidence"] = structural["formatting"].get("structure_confidence", "unverified")
        chapter["translate_default"] = chapter["role"] in {"main", "unclassified"}
        chapter["id"] = stable(book_id, version, "chapter", chapter["ordinal"], chapter["start"])
        chapter["hash"] = sha(text[chapter["start"]:chapter["end"]])
        chapter["locator"] = dict(chapter["blocks"][0]["locator"])
        if "hierarchy_level" in structural["formatting"]:
            chapter["locator"]["hierarchy_level"] = structural["formatting"]["hierarchy_level"]
        # New OCR extractions keep page/method boundaries in both translation
        # units and retrieval chunks. A citation for page N must never contain
        # source text from page N+1. Legacy canonical IDs remain unchanged.
        ranges = [(chapter["start"], chapter["end"], chapter["locator"], chapter["role"], chapter["translate_default"])]
        if extracted.pipeline_fingerprint:
            scoped = chapter["blocks"]
            ranges = []
            for index, block in enumerate(scoped):
                following = scoped[index + 1] if index + 1 < len(scoped) else None
                start = block["start"]
                end = following["start"] if following else chapter["end"]
                locator = block["locator"]
                role = block["formatting"].get("role", "main")
                include = block["formatting"].get("translate_default", True)
                if ranges and (ranges[-1][2].get("page"), ranges[-1][2].get("extraction_method"), ranges[-1][3], ranges[-1][4]) == (
                    locator.get("page"), locator.get("extraction_method"), role, include):
                    ranges[-1] = (ranges[-1][0], end, ranges[-1][2], role, include)
                else:
                    ranges.append((start, end, locator, role, include))
        unit_number = 0
        for range_start, range_end, locator, role, include in ranges:
            cursor = range_start
            while cursor < range_end:
                stop = min(cursor + effective_unit_chars, range_end)
                if stop < range_end:
                    boundary = text.rfind("\n\n", cursor + effective_unit_chars // 2, stop)
                    if boundary > cursor:
                        stop = boundary + 2
                    else:
                        boundary = text.rfind(" ", cursor + effective_unit_chars // 2, stop)
                        if boundary > cursor:
                            stop = boundary + 1
                if stop <= cursor:
                    raise ExtractionError("segmentation_failed", "Cannot segment document")
                if text[cursor:stop].strip():
                    unit_number += 1
                    units.append({"id": stable(book_id, version, "unit", chapter["ordinal"], unit_number, cursor),
                        "chapter_id": chapter["id"], "ordinal": unit_number, "start": cursor,
                        "end": stop, "hash": sha(text[cursor:stop]), "locator": locator,
                        "role": role, "translate_default": include})
                cursor = stop
        for range_start, range_end, locator, role, include in ranges:
            cursor = range_start
            while cursor < range_end:
                stop = min(cursor + effective_chunk_chars, range_end)
                if text[cursor:stop].strip():
                    ordinal = len(chunks) + 1
                    chunk_id = stable(book_id, version, "chunk", ordinal, cursor, sha(text[cursor:stop]))
                    chunks.append({"id": chunk_id, "ordinal": ordinal, "chapter_id": chapter["id"],
                        "start": cursor, "end": stop, "hash": sha(text[cursor:stop]),
                        "locator": locator, "role": role,
                        "unit_ids": [u["id"] for u in units if u["chapter_id"] == chapter["id"] and
                                     u["start"] < stop and u["end"] > cursor]})
                if stop == range_end:
                    break
                cursor = stop - effective_overlap
        del chapter["blocks"]
    if not chunks or not units:
        raise ExtractionError("incomplete_document", "Document has no translation or retrieval units")
    return Canonical(text, blocks, chapters, units, chunks, version, sha(text))
