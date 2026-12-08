"""Private development object store; never shares a production R2 bucket."""

import hashlib
import os
import tempfile
from pathlib import Path, PurePosixPath

from fastapi import HTTPException


BACKEND_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = (BACKEND_DIR / "data").resolve()


def _root() -> Path:
    configured = os.getenv("LOCAL_STORAGE_ROOT")
    if not configured:
        raise HTTPException(503, "Local development storage is not configured")
    value = Path(configured)
    root = (value if value.is_absolute() else BACKEND_DIR / value).resolve()
    if not root.is_relative_to(DATA_DIR) or root == DATA_DIR:
        raise HTTPException(503, "Local storage must be inside backend/data")
    return root


def _path(key: str) -> Path:
    parts = PurePosixPath(key)
    if (not key or key.startswith("/") or "\\" in key or "//" in key
            or any(part in ("", ".", "..") for part in parts.parts)):
        raise HTTPException(400, "Invalid storage key")
    root = _root()
    destination = root.joinpath(*parts.parts).resolve()
    if not destination.is_relative_to(root):
        raise HTTPException(400, "Invalid storage key")
    return destination


def _digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            sha.update(chunk)
    return sha.hexdigest()


def write_stream(stream, key: str, sha256: str | None = None) -> None:
    target = _path(key)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=target.parent, prefix=".pending-",
                                         delete=False) as temporary:
            temp_name = Path(temporary.name)
            digest = hashlib.sha256()
            stream.seek(0)
            while chunk := stream.read(1024 * 1024):
                temporary.write(chunk)
                digest.update(chunk)
        actual = digest.hexdigest()
        if sha256 and actual != sha256:
            raise HTTPException(409, "Source hash changed during upload")
        if target.exists():
            if _digest(target) != actual:
                raise HTTPException(409, "Storage key already has different content")
            return
        os.replace(temp_name, target)
        temp_name = None
    finally:
        if temp_name is not None:
            temp_name.unlink(missing_ok=True)


def read_to_file(key: str, stream, max_bytes: int) -> None:
    target = _path(key)
    if not target.is_file():
        raise HTTPException(404, "File not found in storage")
    if target.stat().st_size > max_bytes:
        raise HTTPException(413, "Stored source exceeds configured limit")
    with target.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            stream.write(chunk)
    stream.seek(0)


def read_bytes(key: str) -> bytes:
    target = _path(key)
    if not target.is_file():
        raise HTTPException(404, "File not found in storage")
    return target.read_bytes()


def read_range(key: str, start: int, end: int) -> bytes:
    if start < 0 or end <= start:
        raise ValueError("Invalid source range")
    target = _path(key)
    if not target.is_file():
        raise HTTPException(404, "File not found in storage")
    with target.open("rb") as source:
        source.seek(start)
        content = source.read(end - start)
    if len(content) != end - start:
        raise HTTPException(502, "Source range is incomplete")
    return content


def object_sha256(key: str) -> str | None:
    target = _path(key)
    return _digest(target) if target.is_file() else None


def delete(key: str) -> bool:
    target = _path(key)
    target.unlink(missing_ok=True)
    return True
