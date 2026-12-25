"""Request-scoped MCP caller context."""

from contextvars import ContextVar

acting_user: ContextVar[str | None] = ContextVar("mcp_acting_user", default=None)
acting_tag: ContextVar[str | None] = ContextVar("mcp_acting_tag", default=None)
acting_scopes: ContextVar[list[str] | None] = ContextVar("mcp_acting_scopes", default=None)


def get_acting_user() -> str | None:
    return acting_user.get()


def get_acting_tag() -> str | None:
    return acting_tag.get()


def get_acting_scopes() -> list[str]:
    scopes = acting_scopes.get()
    return scopes if scopes is not None else ["leads:read", "leads:write"]
