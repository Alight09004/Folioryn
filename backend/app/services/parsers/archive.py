"""Preflight OOXML/EPUB archives before passing them to a parser."""

import posixpath
import os
import zipfile
from pathlib import Path

from .base import ExtractionError


def safe_name(name: str) -> str:
    if not name or "\\" in name or name.startswith("/") or "\x00" in name:
        raise ExtractionError("unsafe_archive", "Archive contains an unsafe member name")
    parts = name.split("/")
    if any(part in {"..", ""} for part in parts[:-1]) or ".." in parts:
        raise ExtractionError("unsafe_archive", "Archive contains a traversal path")
    return posixpath.normpath(name)


def checked_archive(path: Path, max_expanded: int | None = None,
                    max_members: int | None = None) -> zipfile.ZipFile:
    max_expanded = max_expanded or int(os.getenv("D1_MAX_ARCHIVE_EXPANDED_BYTES", str(200 * 1024 * 1024)))
    max_members = max_members or int(os.getenv("D1_MAX_ARCHIVE_MEMBERS", "5000"))
    try:
        archive = zipfile.ZipFile(path)
        names = set()
        total = 0
        infos = archive.infolist()
        if len(infos) > max_members:
            raise ExtractionError("resource_limit", "Archive has too many entries")
        for info in infos:
            name = safe_name(info.filename)
            if name.casefold() in names:
                raise ExtractionError("unsafe_archive", "Archive contains duplicate paths")
            names.add(name.casefold())
            if info.flag_bits & 1:
                raise ExtractionError("encrypted_document", "Encrypted archive is unsupported")
            if info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                raise ExtractionError("unsupported_archive", "Unsupported archive compression")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ExtractionError("unsafe_archive", "Archive symlinks are unsupported")
            if info.file_size > 20 * 1024 * 1024 and name.lower().endswith((".xml", ".xhtml", ".html")):
                raise ExtractionError("resource_limit", "Archive markup member is too large")
            total += info.file_size
            if total > max_expanded or info.file_size > max(info.compress_size, 1) * 100:
                raise ExtractionError("resource_limit", "Archive expansion limit exceeded")
        return archive
    except ExtractionError:
        if "archive" in locals():
            archive.close()
        raise
    except (zipfile.BadZipFile, OSError) as exc:
        raise ExtractionError("invalid_archive", "Archive cannot be read") from exc


def read_member(archive: zipfile.ZipFile, name: str, limit: int = 20 * 1024 * 1024) -> bytes:
    try:
        info = archive.getinfo(safe_name(name))
        if info.file_size > limit:
            raise ExtractionError("resource_limit", "Archive member is too large")
        with archive.open(info) as stream:
            data = stream.read(limit + 1)
        if len(data) > limit or len(data) != info.file_size:
            raise ExtractionError("resource_limit", "Archive member size mismatch")
        return data
    except KeyError as exc:
        raise ExtractionError("invalid_archive", "Required archive member is missing") from exc
    except (zipfile.BadZipFile, RuntimeError, OSError) as exc:
        raise ExtractionError("invalid_archive", "Archive member cannot be read") from exc
