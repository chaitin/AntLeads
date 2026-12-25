"""Dual-key signed session cookies (current + previous rotation key)."""

import json
from base64 import b64decode, b64encode
from datetime import datetime
from typing import Any, Literal

from itsdangerous import TimestampSigner
from itsdangerous.exc import BadSignature
from starlette.datastructures import MutableHeaders
from starlette.middleware.sessions import Session
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Message, Receive, Scope, Send


def sign_session_value(secret_key: str, data: dict[str, Any]) -> str:
    """Serialize and sign a session payload with the current key."""
    signer = TimestampSigner(str(secret_key))
    encoded = b64encode(json.dumps(data).encode("utf-8"))
    return signer.sign(encoded).decode("utf-8")


def unsign_session_value(
    secret_key: str,
    cookie_value: str,
    max_age: int | None,
) -> dict[str, Any] | None:
    """Validate and decode a session cookie with one key."""
    signer = TimestampSigner(str(secret_key))
    try:
        data = signer.unsign(cookie_value.encode("utf-8"), max_age=max_age)
        decoded = json.loads(b64decode(data))
        return decoded if isinstance(decoded, dict) else None
    except (BadSignature, ValueError, json.JSONDecodeError):
        return None


def previous_key_is_active(expires_at: datetime | None) -> bool:
    if expires_at is None:
        return True
    return datetime.utcnow() < expires_at


class DualKeySessionMiddleware:
    """Session middleware signing with the primary key and verifying one previous key."""

    def __init__(
        self,
        app: ASGIApp,
        secret_key: str,
        previous_secret_key: str = "",
        previous_expires_at: datetime | None = None,
        session_cookie: str = "session",
        max_age: int | None = 14 * 24 * 60 * 60,
        path: str = "/",
        same_site: Literal["lax", "strict", "none"] = "lax",
        https_only: bool = False,
        domain: str | None = None,
        partitioned: bool = False,
    ) -> None:
        self.app = app
        self.secret_key = secret_key
        self.previous_secret_key = previous_secret_key
        self.previous_expires_at = previous_expires_at
        self.session_cookie = session_cookie
        self.max_age = max_age
        self.path = path
        self.security_flags = "httponly; samesite=" + same_site
        if https_only:
            self.security_flags += "; secure"
        if domain is not None:
            self.security_flags += f"; domain={domain}"
        if partitioned:
            self.security_flags += "; partitioned"

    def _can_use_previous(self) -> bool:
        return bool(self.previous_secret_key) and previous_key_is_active(self.previous_expires_at)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):  # pragma: no cover
            await self.app(scope, receive, send)
            return

        connection = HTTPConnection(scope)
        initial_session_was_empty = True
        refresh_cookie = False

        if self.session_cookie in connection.cookies:
            cookie_value = connection.cookies[self.session_cookie]
            loaded = unsign_session_value(self.secret_key, cookie_value, self.max_age)
            if loaded is None and self._can_use_previous():
                loaded = unsign_session_value(self.previous_secret_key, cookie_value, self.max_age)
                refresh_cookie = loaded is not None
            if loaded is not None:
                scope["session"] = Session(loaded)
                initial_session_was_empty = False
            else:
                scope["session"] = Session()
        else:
            scope["session"] = Session()

        def cookie_header(value: str, max_age: int | None) -> str:
            max_age_part = f"Max-Age={max_age}; " if max_age is not None else ""
            return (
                f"{self.session_cookie}={value}; path={self.path}; "
                f"{max_age_part}{self.security_flags}"
            )

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                session: Session = scope["session"]
                message.setdefault("headers", [])
                headers = MutableHeaders(scope=message)
                if session.accessed:
                    headers.add_vary_header("Cookie")
                if session.modified and session:
                    value = sign_session_value(self.secret_key, dict(session))
                    headers.append("Set-Cookie", cookie_header(value, self.max_age))
                elif session.modified and not initial_session_was_empty:
                    headers.append(
                        "Set-Cookie",
                        f"{self.session_cookie}=null; path={self.path}; "
                        f"expires=Thu, 01 Jan 1970 00:00:00 GMT; {self.security_flags}",
                    )
                elif refresh_cookie and session:
                    value = sign_session_value(self.secret_key, dict(session))
                    headers.append("Set-Cookie", cookie_header(value, self.max_age))
            await send(message)

        await self.app(scope, receive, send_wrapper)
