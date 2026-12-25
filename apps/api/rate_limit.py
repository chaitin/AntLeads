"""In-memory sliding-window rate limiting for authentication and sensitive APIs.

Counters live in this single Uvicorn process and reset on restart. Multiple workers would
require a shared store (for example Redis); the current deployment runs one process.
"""

from __future__ import annotations

import hashlib
import math
import threading
import time
from collections import deque
from typing import Callable

from fastapi import HTTPException, Request

# Login limits (per 5 minutes): 20 attempts per client IP and 10 per normalized username.
LOGIN_IP_BUCKET = "login:ip"
LOGIN_USERNAME_BUCKET = "login:username"
LOGIN_IP_LIMIT = 20
LOGIN_USER_LIMIT = 10
LOGIN_WINDOW_SECONDS = 300

# Lead API: 120 requests/minute per actor; bulk import additionally 10/minute per actor.
LEADS_BUCKET = "leads"
LEADS_RATE_LIMIT = 120
LEADS_WINDOW_SECONDS = 60
LEADS_IMPORT_BUCKET = "leads:import"
LEADS_IMPORT_RATE_LIMIT = 10

# Company/contact/touch API: 120 requests/minute per actor (same as leads API).
COMPANIES_BUCKET = "companies"
COMPANIES_RATE_LIMIT = 120
COMPANIES_WINDOW_SECONDS = 60

# Admin import/export: 10 requests/minute combined per admin actor (or IP fallback).
DATA_TRANSFER_BUCKET = "data:transfer"
DATA_TRANSFER_RATE_LIMIT = 10
DATA_TRANSFER_WINDOW_SECONDS = 60

# LinkedIn browser bridge: 240 requests/minute per actor (extension sync + action polling).
LINKEDIN_BUCKET = "linkedin"
LINKEDIN_RATE_LIMIT = 240
LINKEDIN_WINDOW_SECONDS = 60

RATE_LIMIT_DETAIL = "Too many requests. Please try again later."
CLEANUP_SIZE_THRESHOLD = 1000


class SlidingWindowLimiter:
    """Per-key sliding-window limiter backed by timestamp deques."""

    def __init__(self, window_seconds: float = 60):
        self.window_seconds = float(window_seconds)
        self._hits: dict[str, deque[float]] = {}
        self._last_cleanup = 0.0
        self._lock = threading.Lock()

    def _prune(self, hits: deque[float], now: float) -> None:
        cutoff = now - self.window_seconds
        while hits and hits[0] <= cutoff:
            hits.popleft()

    def _cleanup_locked(self, now: float) -> int:
        cutoff = now - self.window_seconds
        stale_keys = [key for key, hits in self._hits.items() if not hits or hits[-1] <= cutoff]
        for key in stale_keys:
            del self._hits[key]
        self._last_cleanup = now
        return len(stale_keys)

    def cleanup(self, now: float | None = None) -> int:
        """Remove keys with no hits inside the current window; return number removed."""
        now = time.time() if now is None else now
        with self._lock:
            return self._cleanup_locked(now)

    def allow(self, key: str, limit: int, now: float | None = None) -> bool:
        """Record a hit and return False when the key exceeds the limit in the window."""
        now = time.time() if now is None else now
        limit = max(1, int(limit))
        with self._lock:
            if (
                now - self._last_cleanup >= self.window_seconds
                or len(self._hits) > CLEANUP_SIZE_THRESHOLD
            ):
                self._cleanup_locked(now)
            hits = self._hits.setdefault(key, deque())
            self._prune(hits, now)
            if len(hits) >= limit:
                return False
            hits.append(now)
            return True

    def retry_after(self, key: str, now: float | None = None) -> int:
        """Seconds until the oldest hit for key leaves the window (0 when none stored)."""
        now = time.time() if now is None else now
        with self._lock:
            hits = self._hits.get(key)
            if not hits:
                return 0
            self._prune(hits, now)
            if not hits:
                return 0
            return max(1, math.ceil(hits[0] + self.window_seconds - now))

    def reset(self, key: str | None = None) -> None:
        """Clear one key, or all keys when key is omitted."""
        with self._lock:
            if key is None:
                self._hits.clear()
            else:
                self._hits.pop(key, None)

    def __len__(self) -> int:
        with self._lock:
            return len(self._hits)


_limiters: dict[str, SlidingWindowLimiter] = {}
_limiters_lock = threading.Lock()


def get_limiter(bucket: str, window: int) -> SlidingWindowLimiter:
    """Return the shared limiter for a named bucket."""
    with _limiters_lock:
        limiter = _limiters.get(bucket)
        if limiter is None:
            limiter = SlidingWindowLimiter(window_seconds=window)
            _limiters[bucket] = limiter
        return limiter


def reset_rate_limit(bucket: str, key: str | None = None) -> None:
    """Reset one key (or the whole bucket) for tests or explicit recovery."""
    with _limiters_lock:
        limiter = _limiters.get(bucket)
    if limiter is not None:
        limiter.reset(key)


def reset_rate_limits(key: str | None = None) -> None:
    """Reset all configured limiters (used between tests)."""
    with _limiters_lock:
        limiters = list(_limiters.values())
    for limiter in limiters:
        limiter.reset(key)


def get_client_ip(request: Request) -> str:
    """Return the connected peer IP; never trust X-Forwarded-For unless Uvicorn proxy headers do."""
    client = getattr(request, "client", None)
    host = getattr(client, "host", None) if client is not None else None
    return str(host) if host else "unknown"


def get_actor_key(request: Request) -> str:
    """Return session user id, hashed Authorization header, or client IP (never raw token)."""
    scope = getattr(request, "scope", {}) or {}
    session = scope.get("session") or {}
    user_id = session.get("user_id") if isinstance(session, dict) else None
    if user_id:
        return str(user_id)
    headers = getattr(request, "headers", None)
    authorization = headers.get("authorization", "") if headers is not None else ""
    if authorization:
        return hashlib.sha256(authorization.encode("utf-8")).hexdigest()[:16]
    return get_client_ip(request)


def enforce_rate_limit(bucket: str, key: str, limit: int, window: int) -> None:
    """Raise HTTP 429 with Retry-After when the key is over the limit."""
    limiter = get_limiter(bucket, window)
    if limiter.allow(key, limit):
        return
    retry_after = limiter.retry_after(key)
    raise HTTPException(
        status_code=429,
        detail=RATE_LIMIT_DETAIL,
        headers={"Retry-After": str(retry_after)},
    )


def rate_limit(bucket: str, limit: int, window: int) -> Callable[[Request], None]:
    """FastAPI dependency checking the per-actor limit for a bucket before endpoint execution."""

    def dependency(request: Request) -> None:
        enforce_rate_limit(bucket, get_actor_key(request), limit, window)

    return dependency
