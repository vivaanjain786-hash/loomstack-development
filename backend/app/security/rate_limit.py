"""Shared-store rate limiting with Redis backend and bounded in-process fallback."""

from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict

logger = logging.getLogger(__name__)

_MEMORY_WINDOWS: dict[str, list[float]] = defaultdict(list)
_MEMORY_LOCK = threading.Lock()
_MAX_MEMORY_KEYS = 4096


def reset_memory_rate_limits() -> None:
    """Clear in-process fallback windows (intended for tests)."""
    with _MEMORY_LOCK:
        _MEMORY_WINDOWS.clear()


def _check_redis(
    redis_url: str,
    key: str,
    *,
    limit: int,
    window_seconds: int,
) -> bool | None:
    """Return True if allowed, False if rate-limited, or None if Redis is unavailable."""
    try:
        import redis
    except ImportError:
        return None
    try:
        client = redis.from_url(redis_url, socket_connect_timeout=1, socket_timeout=1)
        bucket = f"loomstack:rl:{key}"
        pipe = client.pipeline()
        pipe.incr(bucket)
        pipe.ttl(bucket)
        count, ttl = pipe.execute()
        if int(ttl) < 0:
            client.expire(bucket, window_seconds)
        return int(count) <= limit
    except Exception as exc:
        logger.warning("Redis rate limiter unavailable, falling back to memory: %s", exc)
        return None


def check_rate_limit(
    key: str,
    *,
    limit: int,
    window_seconds: int,
    redis_url: str = "",
    now: float | None = None,
) -> bool:
    """Return True when the request is within the rate limit, False otherwise."""
    if redis_url:
        decision = _check_redis(
            redis_url,
            key,
            limit=limit,
            window_seconds=window_seconds,
        )
        if decision is not None:
            return decision

    current = time.monotonic() if now is None else now
    cutoff = current - window_seconds
    with _MEMORY_LOCK:
        if len(_MEMORY_WINDOWS) >= _MAX_MEMORY_KEYS and key not in _MEMORY_WINDOWS:
            # Prune stale keys to keep memory bounded under high cardinality.
            stale = [k for k, ts in _MEMORY_WINDOWS.items() if not ts or ts[-1] <= cutoff]
            for stale_key in stale:
                _MEMORY_WINDOWS.pop(stale_key, None)
        attempts = [ts for ts in _MEMORY_WINDOWS.get(key, []) if ts > cutoff]
        if len(attempts) >= limit:
            _MEMORY_WINDOWS[key] = attempts
            return False
        attempts.append(current)
        _MEMORY_WINDOWS[key] = attempts
        return True
