"""Fixed-window rate limiter backed by Redis, with an in-process fallback when Redis is unreachable
(e.g. an edge server whose Redis restarted). Failing open on limiter errors is deliberate for billing paths;
the limiter is applied to auth and AI endpoints."""

from __future__ import annotations

import threading
import time

import redis
import structlog

from app.core.config import get_settings
from app.core.errors import RateLimited

log = structlog.get_logger(__name__)
_local: dict[str, tuple[int, float]] = {}
_lock = threading.Lock()
_client: redis.Redis | None = None


def _redis() -> redis.Redis | None:
    global _client
    if _client is None:
        try:
            _client = redis.Redis.from_url(get_settings().redis_url, socket_timeout=0.3, socket_connect_timeout=0.3)
        except Exception:  # noqa: BLE001 - limiter must never break the request path
            return None
    return _client


def hit(key: str, limit: int, window_seconds: int = 60) -> None:
    bucket = f"rl:{key}:{int(time.time() // window_seconds)}"
    count: int | None = None
    client = _redis()
    if client is not None:
        try:
            pipe = client.pipeline()
            pipe.incr(bucket)
            pipe.expire(bucket, window_seconds + 5)
            count = int(pipe.execute()[0])
        except redis.RedisError:
            count = None
    if count is None:
        with _lock:
            c, exp = _local.get(bucket, (0, time.time() + window_seconds))
            c += 1
            _local[bucket] = (c, exp)
            for k in [k for k, (_, e) in _local.items() if e < time.time()]:
                _local.pop(k, None)
            count = c
    if count > limit:
        raise RateLimited("Too many requests, please wait a moment", details={"retry_after_seconds": window_seconds})


def reset_local() -> None:
    with _lock:
        _local.clear()
