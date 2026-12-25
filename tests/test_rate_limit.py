"""Tests for rate limiting (limiter, actor keys, login and sensitive endpoints)."""

import hashlib
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request

from apps.api.database import Base, get_db
from apps.api.models import UserORM
from apps.api.rate_limit import (
    RATE_LIMIT_DETAIL,
    SlidingWindowLimiter,
    get_actor_key,
    get_client_ip,
    rate_limit,
    reset_rate_limit,
    reset_rate_limits,
)
from apps.api.routes.admin import require_admin
from apps.api.routes.auth import LoginRequest, login
from apps.api.routes import data as data_routes
from apps.api.routes import leads as leads_routes
from apps.api.security import hash_password


@pytest.fixture(autouse=True)
def _clear_limiters():
    reset_rate_limits()
    yield
    reset_rate_limits()


def _request(
    *,
    ip: str = "192.0.2.10",
    user_id: str | None = None,
    authorization: str | None = None,
    forwarded_for: str | None = None,
) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if authorization is not None:
        headers.append((b"authorization", authorization.encode("utf-8")))
    if forwarded_for is not None:
        headers.append((b"x-forwarded-for", forwarded_for.encode("utf-8")))
    session: dict = {}
    if user_id is not None:
        session["user_id"] = user_id
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": headers,
        "client": (ip, 12345),
        "session": session,
    }
    return Request(scope)


def test_sliding_window_window_retry_after_and_reset():
    limiter = SlidingWindowLimiter(window_seconds=60)
    assert limiter.allow("key", 2, now=100.0) is True
    assert limiter.allow("key", 2, now=110.0) is True
    assert limiter.allow("key", 2, now=120.0) is False
    assert limiter.retry_after("key", now=120.0) == 40
    assert limiter.allow("key", 2, now=159.9) is False
    assert limiter.retry_after("key", now=159.9) == 1
    assert limiter.allow("key", 2, now=160.0) is True
    assert limiter.allow("other", 1, now=160.0) is True
    assert limiter.retry_after("missing", now=160.0) == 0

    limiter.reset("key")
    assert limiter.allow("key", 1, now=161.0) is True
    assert len(limiter) == 2
    limiter.reset()
    assert len(limiter) == 0


def test_limiter_cleanup_removes_stale_keys():
    limiter = SlidingWindowLimiter(window_seconds=60)
    assert limiter.allow("old", 10, now=100.0) is True
    assert limiter.allow("fresh", 10, now=110.0) is True
    assert len(limiter) == 2
    assert limiter.cleanup(now=165.0) == 1
    assert len(limiter) == 1
    assert limiter.allow("new", 10, now=230.0) is True
    assert len(limiter) == 1


def test_actor_and_ip_keys_do_not_trust_forwarded_for_or_leak_tokens():
    request = _request(
        ip="203.0.113.5",
        user_id="user-123",
        authorization="Bearer super-secret-token",
        forwarded_for="198.51.100.99",
    )
    assert get_client_ip(request) == "203.0.113.5"
    assert get_actor_key(request) == "user-123"

    bearer_request = _request(
        ip="203.0.113.6",
        authorization="Bearer super-secret-token",
    )
    digest = hashlib.sha256(b"Bearer super-secret-token").hexdigest()[:16]
    assert get_actor_key(bearer_request) == digest
    assert len(get_actor_key(bearer_request)) == 16
    assert "super-secret-token" not in get_actor_key(bearer_request)

    ip_request = _request(ip="203.0.113.7")
    assert get_actor_key(ip_request) == "203.0.113.7"


def test_rate_limit_dependency_returns_429_with_retry_after():
    dependency = rate_limit("unit-bucket", 2, 60)
    request = _request(ip="203.0.113.8")
    dependency(request)
    dependency(request)
    with pytest.raises(HTTPException) as exc_info:
        dependency(request)
    assert exc_info.value.status_code == 429
    assert exc_info.value.detail == RATE_LIMIT_DETAIL
    assert int(exc_info.value.headers["Retry-After"]) >= 1
    reset_rate_limit("unit-bucket")
    dependency(request)


async def _make_login_db(username: str = "alice", password: str = "correct-horse"):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    session = factory()
    session.add(
        UserORM(
            username=username,
            password_hash=hash_password(password),
            is_admin=True,
            is_active=True,
            must_change_password=False,
        )
    )
    await session.commit()
    return engine, session


async def _login(db, username: str, password: str, ip: str = "192.0.2.20"):
    request = _request(ip=ip)
    payload = LoginRequest(username=username, password=password)
    try:
        result = await login(payload, request, db=db)
        return result, request, None
    except HTTPException as exc:
        return None, request, exc


@pytest.mark.asyncio
async def test_login_blocks_username_after_10_failed_attempts():
    engine, session = await _make_login_db()
    try:
        for _ in range(10):
            _, _, error = await _login(session, "Alice", "wrong-password")
            assert error is not None
            assert error.status_code == 401
            assert error.detail == "Invalid username or password"
        _, _, error = await _login(session, "alice", "correct-horse")
        assert error is not None
        assert error.status_code == 429
        assert error.detail == RATE_LIMIT_DETAIL
        assert int(error.headers["Retry-After"]) >= 1
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_login_blocks_ip_after_20_attempts_with_different_usernames():
    engine, session = await _make_login_db()
    try:
        for index in range(20):
            _, _, error = await _login(session, f"ghost-{index}", "wrong-password", ip="192.0.2.21")
            assert error is not None
            assert error.status_code == 401
            assert error.detail == "Invalid username or password"
        _, _, error = await _login(session, "ghost-final", "wrong-password", ip="192.0.2.21")
        assert error is not None
        assert error.status_code == 429
        assert error.detail == RATE_LIMIT_DETAIL
        assert int(error.headers["Retry-After"]) >= 1
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_nonexistent_user_has_same_401_and_counts_toward_limit():
    engine, session = await _make_login_db()
    try:
        for _ in range(10):
            _, _, error = await _login(session, "does-not-exist", "whatever", ip="192.0.2.22")
            assert error is not None
            assert error.status_code == 401
            assert error.detail == "Invalid username or password"
        _, _, error = await _login(session, "does-not-exist", "whatever", ip="192.0.2.22")
        assert error is not None
        assert error.status_code == 429
        assert int(error.headers["Retry-After"]) >= 1
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_successful_login_resets_username_counter():
    engine, session = await _make_login_db()
    try:
        for _ in range(9):
            _, _, error = await _login(session, "alice", "wrong-password")
            assert error is not None and error.status_code == 401
        result, request, error = await _login(session, "  ALICE  ", "correct-horse")
        assert error is None
        assert result["user"]["username"] == "alice"
        assert request.session["user_id"]

        # Without the successful-login reset this next attempt would already be 429.
        _, _, error = await _login(session, "alice", "wrong-password")
        assert error is not None
        assert error.status_code == 401
    finally:
        await session.close()
        await engine.dispose()


def test_login_request_length_limits():
    with pytest.raises(ValidationError):
        LoginRequest(username="a" * 151, password="x")
    with pytest.raises(ValidationError):
        LoginRequest(username="alice", password="x" * 1025)


class _FakeResult:
    def scalar_one(self):
        return 0

    def scalars(self):
        return self

    def all(self):
        return []


class _FakeDB:
    async def execute(self, *args, **kwargs):
        return _FakeResult()

    async def commit(self):
        return None

    def add(self, obj):
        return None


def _leads_client() -> TestClient:
    app = FastAPI()
    app.include_router(leads_routes.router, prefix="/api/v1/leads")

    async def override_db():
        yield _FakeDB()

    app.dependency_overrides[get_db] = override_db
    return TestClient(app)


def _data_client() -> TestClient:
    app = FastAPI()
    app.include_router(data_routes.router, prefix="/api/v1/data")

    async def override_db():
        yield _FakeDB()

    async def override_admin():
        return SimpleNamespace(id="admin-id", username="admin", is_admin=True, is_active=True)

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[require_admin] = override_admin
    return TestClient(app)


def test_leads_endpoints_have_general_and_import_limits():
    client = _leads_client()
    for _ in range(120):
        response = client.get("/api/v1/leads/")
        assert response.status_code == 200, response.text
    response = client.get("/api/v1/leads/")
    assert response.status_code == 429
    assert response.json()["detail"] == RATE_LIMIT_DETAIL
    assert int(response.headers["Retry-After"]) >= 1

    reset_rate_limits()
    payload = {"source": "import", "leads": [{"name": "Lead", "source": "import"}]}
    for _ in range(10):
        response = client.post("/api/v1/leads/import", json=payload)
        assert response.status_code == 200, response.text
    response = client.post("/api/v1/leads/import", json=payload)
    assert response.status_code == 429
    assert response.json()["detail"] == RATE_LIMIT_DETAIL
    assert int(response.headers["Retry-After"]) >= 1


def test_data_export_and_import_share_admin_limit():
    client = _data_client()
    for _ in range(10):
        response = client.post("/api/v1/data/export/preview", json={"scope": "all"})
        assert response.status_code == 200, response.text
    response = client.post("/api/v1/data/export/preview", json={"scope": "all"})
    assert response.status_code == 429
    assert response.json()["detail"] == RATE_LIMIT_DETAIL
    assert int(response.headers["Retry-After"]) >= 1

    upload = {"file": ("leads.csv", b"name;email\nTest;test@example.com\n", "text/csv")}
    response = client.post("/api/v1/data/import/preview", files=upload)
    assert response.status_code == 429
    assert response.json()["detail"] == RATE_LIMIT_DETAIL

    response = client.post("/api/v1/data/import/commit", files=upload)
    assert response.status_code == 429
    assert response.json()["detail"] == RATE_LIMIT_DETAIL

    reset_rate_limits()
    for _ in range(10):
        response = client.post("/api/v1/data/export", json={"format": "csv", "scope": "all"})
        assert response.status_code == 200, response.text
    response = client.post("/api/v1/data/export", json={"format": "csv", "scope": "all"})
    assert response.status_code == 429
    assert response.json()["detail"] == RATE_LIMIT_DETAIL
