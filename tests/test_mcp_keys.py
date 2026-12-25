"""Tests for individual MCP API key helpers."""

from datetime import datetime, timedelta

from apps.api.services.mcp_keys import (
    RateLimiter,
    generate_api_token,
    has_scope,
    hash_api_token,
    key_status,
    normalize_scopes,
    scopes_as_text,
    scopes_from_text,
    token_display_prefix,
)


def test_token_generation_and_hash():
    token = generate_api_token()
    assert token.startswith("adk_")
    assert len(token) > 20
    assert len(hash_api_token(token)) == 64
    assert hash_api_token(token) == hash_api_token(token)
    assert token_display_prefix(token) == token[:12]
    assert generate_api_token() != token


def test_key_status_expiry_and_revocation():
    now = datetime(2026, 12, 20, 12, 0, 0)
    assert key_status(None, None, now) == "active"
    assert key_status(None, now + timedelta(minutes=1), now) == "active"
    assert key_status(None, now - timedelta(minutes=1), now) == "expired"
    assert key_status(now - timedelta(days=1), now + timedelta(days=1), now) == "revoked"


def test_rate_limiter_window_and_reset():
    limiter = RateLimiter(window_seconds=60)
    assert limiter.allow("key-1", 2, now=100.0) is True
    assert limiter.allow("key-1", 2, now=110.0) is True
    assert limiter.allow("key-1", 2, now=120.0) is False
    assert limiter.allow("key-2", 2, now=120.0) is True
    assert limiter.allow("key-1", 2, now=200.0) is True
    limiter.reset("key-1")
    assert limiter.allow("key-1", 1, now=201.0) is True


def test_scopes_normalization_and_helpers():
    assert normalize_scopes(None) == ["leads:read", "leads:write"]
    assert normalize_scopes(["leads:read", "leads:read"]) == ["leads:read"]
    assert scopes_from_text(scopes_as_text(["leads:read"])) == ["leads:read"]
    assert has_scope(["leads:read"], "leads:read") is True
    assert has_scope(["leads:read"], "leads:write") is False
    try:
        normalize_scopes(["admin:all"])
        raise AssertionError("expected invalid scope error")
    except ValueError as exc:
        assert "Invalid scopes" in str(exc)
    try:
        normalize_scopes([])
        raise AssertionError("expected empty scope error")
    except ValueError as exc:
        assert "At least one scope" in str(exc)
