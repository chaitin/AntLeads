"""Tests for dual-key session cookie rotation."""

from datetime import datetime, timedelta

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from apps.api.session import (
    DualKeySessionMiddleware,
    previous_key_is_active,
    sign_session_value,
    unsign_session_value,
)

OLD_KEY = "old-session-key-" + "a" * 32
NEW_KEY = "new-session-key-" + "b" * 32


def test_sign_and_unsign_with_key():
    cookie = sign_session_value(NEW_KEY, {"user_id": "u1"})
    assert unsign_session_value(NEW_KEY, cookie, 3600) == {"user_id": "u1"}
    assert unsign_session_value(OLD_KEY, cookie, 3600) is None


def test_previous_key_active_until_expiry():
    assert previous_key_is_active(None) is True
    assert previous_key_is_active(datetime.utcnow() + timedelta(hours=1)) is True
    assert previous_key_is_active(datetime.utcnow() - timedelta(seconds=1)) is False


def _make_app(previous_expires_at=None):
    app = FastAPI()
    app.add_middleware(
        DualKeySessionMiddleware,
        secret_key=NEW_KEY,
        previous_secret_key=OLD_KEY,
        previous_expires_at=previous_expires_at,
        session_cookie="antleads_session",
        max_age=3600,
        https_only=False,
    )

    @app.get("/who")
    async def who(request: Request):
        return {"user_id": request.session.get("user_id")}

    return app


def test_old_cookie_is_accepted_with_previous_key_and_refreshed_with_new_key():
    app = _make_app()
    client = TestClient(app)
    old_cookie = sign_session_value(OLD_KEY, {"user_id": "u1"})
    response = client.get("/who", cookies={"antleads_session": old_cookie})
    assert response.status_code == 200
    assert response.json() == {"user_id": "u1"}
    set_cookie = response.headers.get("set-cookie", "")
    assert "antleads_session=" in set_cookie
    new_cookie_value = set_cookie.split("antleads_session=", 1)[1].split(";", 1)[0]
    assert unsign_session_value(NEW_KEY, new_cookie_value, 3600) == {"user_id": "u1"}


def test_expired_previous_key_is_not_accepted():
    app = _make_app(previous_expires_at=datetime.utcnow() - timedelta(seconds=1))
    client = TestClient(app)
    old_cookie = sign_session_value(OLD_KEY, {"user_id": "u1"})
    response = client.get("/who", cookies={"antleads_session": old_cookie})
    assert response.status_code == 200
    assert response.json() == {"user_id": None}
