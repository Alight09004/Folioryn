import os
import logging
from pathlib import Path
from functools import lru_cache
from contextlib import closing

import boto3

from botocore.config import Config
from botocore.exceptions import ClientError, BotoCoreError
from dotenv import load_dotenv
from fastapi import HTTPException
from app.services import local_storage


# Environment configuration
BACKEND_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BACKEND_DIR / ".env")

logger = logging.getLogger(__name__)

R2_BUCKET = os.getenv("R2_BUCKET")
R2_ENDPOINT = os.getenv("R2_ENDPOINT")
R2_ACCESS_KEY_ID = os.getenv("R2_ACCESS_KEY_ID")
R2_SECRET_ACCESS_KEY = os.getenv("R2_SECRET_ACCESS_KEY")
STORAGE_BACKEND = os.getenv("STORAGE_BACKEND", "r2").lower()


def _is_local() -> bool:
    if STORAGE_BACKEND not in {"r2", "local"}:
        raise HTTPException(503, "Storage backend is not supported")
    return STORAGE_BACKEND == "local"


# Validate R2 configuration
def validate_r2_config() -> None:
    required = {
        "R2_BUCKET": R2_BUCKET,
        "R2_ENDPOINT": R2_ENDPOINT,
        "R2_ACCESS_KEY_ID": R2_ACCESS_KEY_ID,
        "R2_SECRET_ACCESS_KEY": R2_SECRET_ACCESS_KEY,
    }

    missing = [
        name for name, value in required.items()
        if not value or not value.strip()
    ]

    if missing:
        logger.error(
            "Missing R2 configuration: %s",
            ", ".join(missing),
        )

        raise HTTPException(
            status_code=503,
            detail="Storage service is not configured",
        )


# Reusable Cloudflare R2 client
@lru_cache(maxsize=1)
def get_r2_client():
    validate_r2_config()

    return boto3.client(
        "s3",
        endpoint_url=R2_ENDPOINT,
        aws_access_key_id=R2_ACCESS_KEY_ID,
        aws_secret_access_key=R2_SECRET_ACCESS_KEY,
        region_name="auto",
        config=Config(
            signature_version="s3v4",
            connect_timeout=10,
            read_timeout=60,
            max_pool_connections=10,
            retries={
                "mode": "standard",
                "total_max_attempts": 3,
            },
        ),
    )


# Upload a file to R2
def upload_file(
    file_bytes: bytes,
    key: str,
    content_type: str = "text/plain",
) -> str:

    if _is_local():
        from io import BytesIO
        local_storage.write_stream(BytesIO(file_bytes), key)
        return key

    try:
        client = get_r2_client()

        client.put_object(
            Bucket=R2_BUCKET,
            Key=key,
            Body=file_bytes,
            ContentType=content_type,
        )

        return key

    except (ClientError, BotoCoreError) as exc:
        logger.error(
            "R2 upload failed: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            status_code=502,
            detail="Failed to upload file to storage",
        ) from exc


# Download a file from R2 into memory
def download_file(key: str) -> bytes:

    if _is_local():
        return local_storage.read_bytes(key)

    try:
        client = get_r2_client()

        response = client.get_object(
            Bucket=R2_BUCKET,
            Key=key,
        )

        with closing(response["Body"]) as stream:
            return stream.read()

    except ClientError as exc:
        error_code = exc.response.get(
            "Error", {}
        ).get("Code")

        if error_code in ("NoSuchKey", "404"):
            raise HTTPException(
                status_code=404,
                detail="File not found in storage",
            ) from exc

        logger.error(
            "R2 download failed: %s",
            error_code,
        )

        raise HTTPException(
            status_code=502,
            detail="Failed to download file from storage",
        ) from exc

    except BotoCoreError as exc:
        logger.error(
            "R2 connection error: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            status_code=502,
            detail="Storage service connection failed",
        ) from exc


def upload_stream(stream, key: str, content_type: str, sha256: str) -> None:
    """Upload a seekable bounded spool without materializing it in memory."""
    if _is_local():
        local_storage.write_stream(stream, key, sha256)
        return
    validate_r2_config()
    stream.seek(0)
    try:
        get_r2_client().upload_fileobj(stream, R2_BUCKET, key,
            ExtraArgs={"ContentType": content_type, "Metadata": {"sha256": sha256}})
    except (ClientError, BotoCoreError, OSError) as exc:
        logger.error("R2 stream upload failed: %s", type(exc).__name__)
        raise HTTPException(502, "Failed to upload source file") from exc


def download_to_file(key: str, stream, max_bytes: int = 25 * 1024 * 1024) -> None:
    if _is_local():
        local_storage.read_to_file(key, stream, max_bytes)
        return
    validate_r2_config()
    try:
        response = get_r2_client().get_object(Bucket=R2_BUCKET, Key=key)
        if response.get("ContentLength", 0) > max_bytes:
            with closing(response["Body"]):
                raise HTTPException(413, "Stored source exceeds configured limit")
        size = 0
        with closing(response["Body"]) as body:
            while chunk := body.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(413, "Stored source exceeds configured limit")
                stream.write(chunk)
        stream.seek(0)
    except (ClientError, BotoCoreError, OSError) as exc:
        logger.error("R2 stream download failed: %s", type(exc).__name__)
        raise HTTPException(502, "Failed to read source file") from exc


def download_limited(key: str, max_bytes: int) -> bytes:
    from io import BytesIO
    stream = BytesIO()
    download_to_file(key, stream, max_bytes=max_bytes)
    return stream.getvalue()


def download_range(key: str, start: int, end: int) -> bytes:
    if start < 0 or end <= start:
        raise ValueError("Invalid source range")
    if _is_local():
        return local_storage.read_range(key, start, end)
    try:
        response = get_r2_client().get_object(Bucket=R2_BUCKET, Key=key,
                                             Range=f"bytes={start}-{end - 1}")
        with closing(response["Body"]) as body:
            content = body.read(end - start + 1)
        if len(content) != end - start:
            raise HTTPException(502, "Source range is incomplete")
        return content
    except (ClientError, BotoCoreError) as exc:
        logger.error("R2 range read failed: %s", type(exc).__name__)
        raise HTTPException(502, "Failed to read source range") from exc


def object_sha256(key: str) -> str | None:
    if _is_local():
        return local_storage.object_sha256(key)
    try:
        response = get_r2_client().head_object(Bucket=R2_BUCKET, Key=key)
        return response.get("Metadata", {}).get("sha256")
    except (ClientError, BotoCoreError) as exc:
        logger.error("R2 head failed: %s", type(exc).__name__)
        raise HTTPException(502, "Failed to verify source object") from exc


# Delete a file from R2
def delete_file(key: str) -> bool:

    if _is_local():
        return local_storage.delete(key)

    try:
        client = get_r2_client()

        client.delete_object(
            Bucket=R2_BUCKET,
            Key=key,
        )

        return True

    except (ClientError, BotoCoreError) as exc:
        logger.error(
            "R2 deletion failed: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            status_code=502,
            detail="Failed to delete file from storage",
        ) from exc


def upload_bytes(
    key: str,
    content: bytes,
    content_type: str,
) -> None:
    upload_file(
        file_bytes=content,
        key=key,
        content_type=content_type,
    )


def delete_object(key: str) -> None:
    delete_file(key)
