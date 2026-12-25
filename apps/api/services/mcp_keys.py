"""Helpers for individual MCP API keys."""

import hashlib
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime

TOKEN_PREFIX = "adk_"
ALLOWED_SCOPES = ["leads:read", "leads:write", "linkedin:read", "linkedin:write"]
DEFAULT_SCOPE_LIST = ["leads:read", "leads:write"]
DEFAULT_SCOPES = "leads:read,leads:write"


def generate_api_token() -> str:
    """Generate a new MCP API token."""
    return f"{TOKEN_PREFIX}{secrets.token_urlsafe(32)}"


def hash_api_token(token: str) -> str:
    """Hash a token for storage."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def token_display_prefix(token: str) -> str:
    """Show only the beginning of the token in listings."""
    return token[:12]


def key_status(
    revoked_at: datetime | None,
    expires_at: datetime | None,
    now: datetime | None = None,
) -> str:
    """Return active, expired or revoked."""
    if revoked_at is not None:
        return "revoked"
    now = now or datetime.utcnow()
    if expires_at is not None and expires_at <= now:
        return "expired"
    return "active"


class RateLimiter:
    """Simple in-memory per-key sliding-window rate limiter."""

    def __init__(self, window_seconds: int = 60):
        self.window_seconds = window_seconds
        self._hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str, limit: int, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        hits = self._hits[key]
        cutoff = now - self.window_seconds
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if len(hits) >= max(1, int(limit)):
            return False
        hits.append(now)
        return True

    def reset(self, key: str | None = None) -> None:
        if key is None:
            self._hits.clear()
        else:
            self._hits.pop(key, None)


mcp_rate_limiter = RateLimiter()


def normalize_scopes(scopes: list[str] | None) -> list[str]:
    """Validate and deduplicate requested scopes."""
    if scopes is None:
        return DEFAULT_SCOPE_LIST.copy()
    cleaned = [str(scope).strip() for scope in scopes if str(scope).strip()]
    if not cleaned:
        raise ValueError("At least one scope is required")
    invalid = [scope for scope in cleaned if scope not in ALLOWED_SCOPES]
    if invalid:
        raise ValueError(f"Invalid scopes: {', '.join(invalid)}")
    return list(dict.fromkeys(cleaned))


def scopes_as_text(scopes: list[str]) -> str:
    return ",".join(scopes)


def scopes_from_text(text: str | None) -> list[str]:
    if not text:
        return DEFAULT_SCOPE_LIST.copy()
    return [scope.strip() for scope in text.split(",") if scope.strip()]


def has_scope(scopes: list[str], required: str) -> bool:
    return required in scopes
