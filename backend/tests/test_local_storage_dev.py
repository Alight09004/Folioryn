"""Local development storage is isolated and preserves the R2 service contract."""

import hashlib
import io
import tempfile
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.services import local_storage, storage


def test_local_storage_roundtrip_is_bounded_and_never_calls_r2(monkeypatch):
    with tempfile.TemporaryDirectory(prefix="test-local-storage-", dir=local_storage.DATA_DIR) as folder:
        monkeypatch.setenv("LOCAL_STORAGE_ROOT", folder)
        monkeypatch.setattr(storage, "STORAGE_BACKEND", "local")
        monkeypatch.setattr(storage, "get_r2_client", lambda: pytest.fail("R2 must remain untouched"))
        key = "users/test/books/synthetic/original.txt"
        source = b"Mara waited for Ilya."
        digest = hashlib.sha256(source).hexdigest()
        storage.upload_stream(io.BytesIO(source), key, "text/plain", digest)
        assert storage.object_sha256(key) == digest
        assert storage.download_file(key) == source
        assert storage.download_range(key, 5, 11) == b"waited"
        output = io.BytesIO()
        storage.download_to_file(key, output, max_bytes=len(source))
        assert output.getvalue() == source
        storage.upload_stream(io.BytesIO(source), key, "text/plain", digest)
        with pytest.raises(HTTPException) as conflict:
            storage.upload_stream(io.BytesIO(b"different"), key, "text/plain",
                                  hashlib.sha256(b"different").hexdigest())
        assert conflict.value.status_code == 409
        with pytest.raises(HTTPException) as oversized:
            storage.download_to_file(key, io.BytesIO(), max_bytes=5)
        assert oversized.value.status_code == 413
        with pytest.raises(HTTPException) as traversal:
            storage.download_file("../outside.txt")
        assert traversal.value.status_code == 400
        assert Path(folder, key).read_bytes() == source
