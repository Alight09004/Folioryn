"""EPUB spine extraction without page-number invention or filesystem extraction."""

import posixpath
import os
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

from defusedxml import ElementTree as safe_xml
from lxml import etree

from .archive import checked_archive, read_member, safe_name
from .base import Extraction, ExtractionError, ParsedBlock

NS = {"c": "urn:oasis:names:tc:opendocument:xmlns:container",
      "o": "http://www.idpf.org/2007/opf",
      "d": "http://purl.org/dc/elements/1.1/"}
BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "pre"}


def _extract_element_text(element) -> str:
    """Extract element text while formatting <ruby>/<rt> cleanly as base(reading) instead of spaces."""
    parts: list[str] = []

    def _walk(node) -> None:
        tag = etree.QName(node).localname.lower() if isinstance(node.tag, str) else ""
        if tag == "rp":
            return
        if tag == "rt":
            rt_text = "".join(node.itertext()).strip()
            if rt_text:
                parts.append(f"({rt_text})")
            return
        if node.text:
            parts.append(node.text)
        for child in node:
            _walk(child)
            if child.tail:
                parts.append(child.tail)

    _walk(element)
    return " ".join("".join(parts).split())


def extract(path: Path, progress=None) -> Extraction:
    deadline = time.monotonic() + int(os.getenv("D1_MAX_STAGE_SECONDS", "3600"))
    with checked_archive(path) as archive:
        names = {x.filename for x in archive.infolist()}
        if "META-INF/encryption.xml" in names:
            raise ExtractionError("drm_unsupported", "Encrypted EPUB content is unsupported")
        try:
            container = safe_xml.fromstring(read_member(archive, "META-INF/container.xml"))
            roots = container.findall(".//c:rootfile", NS)
            if not roots:
                raise ValueError("no package")
            opf_path = safe_name(roots[0].attrib["full-path"])
            opf = safe_xml.fromstring(read_member(archive, opf_path))
        except (ValueError, KeyError, safe_xml.ParseError) as exc:
            raise ExtractionError("invalid_epub", "EPUB package is malformed") from exc
        for node in opf.iter():
            if node.tag.endswith("meta") and (
                node.attrib.get("property") == "rendition:layout" or node.attrib.get("name") == "cover-layout"
            ) and (node.text or node.attrib.get("content", "")).strip() == "pre-paginated":
                raise ExtractionError("fixed_layout_unsupported", "Fixed-layout EPUB needs review")
        manifest = {x.attrib.get("id"): x for x in opf.findall(".//o:manifest/o:item", NS)}
        spine = opf.findall(".//o:spine/o:itemref", NS)
        if not spine:
            raise ExtractionError("invalid_epub", "EPUB spine is empty")
        expected_linear = sum(x.attrib.get("linear") != "no" for x in spine)
        language_node = opf.find(".//d:language", NS)
        blocks = []
        warnings = []
        processed = 0
        for spine_index, ref in enumerate(spine):
            if time.monotonic() > deadline:
                raise ExtractionError("resource_limit", "EPUB processing time limit exceeded")
            item = manifest.get(ref.attrib.get("idref"))
            if item is None:
                raise ExtractionError("invalid_epub", "Spine references missing content")
            if ref.attrib.get("linear") == "no":
                warnings.append("nonlinear_spine_item_skipped")
                continue
            media = item.attrib.get("media-type")
            if media != "application/xhtml+xml":
                raise ExtractionError("unsupported_epub_content", "Spine contains unsupported content")
            href = unquote(urlsplit(item.attrib.get("href", "")).path)
            member = safe_name(posixpath.normpath(posixpath.join(posixpath.dirname(opf_path), href)))
            raw = read_member(archive, member)
            try:
                parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
                root = etree.fromstring(raw, parser=parser)
            except etree.XMLSyntaxError as exc:
                raise ExtractionError("invalid_epub", "EPUB XHTML is malformed") from exc
            body = root.find(".//{http://www.w3.org/1999/xhtml}body")
            if body is None:
                raise ExtractionError("invalid_epub", "EPUB content has no body")
            before = len(blocks)
            for element in body.iter():
                tag = etree.QName(element).localname.lower()
                if tag not in BLOCK_TAGS:
                    continue
                if tag in {"li", "blockquote"} and any(etree.QName(child).localname.lower() in BLOCK_TAGS for child in element):
                    continue
                text = _extract_element_text(element)
                if not text:
                    continue
                kind = "heading" if tag.startswith("h") and tag[1:].isdigit() else "paragraph"
                blocks.append(ParsedBlock(text, kind,
                    {"format": "epub", "spine": spine_index, "href": member,
                     "element_id": element.attrib.get("id"), "path": element.getroottree().getpath(element)},
                    {"tag": tag, "heading_level": int(tag[1]) if kind == "heading" else None}))
            if len(blocks) == before:
                warnings.append("empty_spine_item")
            processed += 1
            if progress and (processed % 10 == 0 or processed == expected_linear):
                progress(processed, expected_linear)
        if not blocks:
            raise ExtractionError("empty_document", "EPUB has no extractable text")
        return Extraction(blocks, expected_linear,
                          processed, warnings, "empty_spine_item" in warnings,
                          language_node.text.strip() if language_node is not None and language_node.text else None)
