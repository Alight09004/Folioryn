"""Lightweight in-memory sliding-window rate limiter for portfolio demo protection."""

from collections import defaultdict, deque
import os
import threading
import time
from fastapi import HTTPException, Request

_LOCK = threading.Lock()
_BUCKETS: dict[str, deque[float]] = defaultdict(deque)


def _client_key(request: Request, scope: str) -> str:
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    host = forwarded or (request.client.host if request.client else "unknown")
    return f"{scope}:{host}"


def enforce_rate_limit(scope: str, max_requests: int, window_seconds: int):
    def dependency(request: Request) -> None:
        if os.getenv("RATE_LIMIT_ENABLED", "1").lower() in {"0", "false", "no"}:
            return
        now = time.monotonic()
        cutoff = now - window_seconds
        key = _client_key(request, scope)
        with _LOCK:
            q = _BUCKETS[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= max_requests:
                raise HTTPException(
                    status_code=429,
                    detail="Bạn thao tác hơi nhanh. Vui lòng thử lại sau ít phút.",
                    headers={"Retry-After": str(window_seconds)},
                )
            q.append(now)

    return dependency


def reset_rate_limits() -> None:
    with _LOCK:
        _BUCKETS.clear()
