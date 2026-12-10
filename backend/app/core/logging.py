"""Lightweight structured JSON logging with correlation IDs and secret redaction."""

from contextvars import ContextVar
import json
import logging
import re
from datetime import datetime, timezone

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

_SECRET_PATTERN = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._\-]+|postgresql(?:\+psycopg)?://[^\s]+|AIza[0-9A-Za-z\-_]{20,}|folioryn_session=[^\s;]+)"
)


def redact_secrets(text: str) -> str:
    if not text:
        return ""
    return _SECRET_PATTERN.sub("[REDACTED]", text)


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id_var.get("-"),
            "msg": redact_secrets(record.getMessage()),
        }
        if record.exc_info:
            payload["exc"] = redact_secrets(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    if getattr(root, "_folioryn_configured", False):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter())
    root.handlers = [handler]
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    root._folioryn_configured = True  # type: ignore[attr-defined]
