"""FastAPI application for uPlay Leads."""

import re
import secrets
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from apps.api.config import settings
from apps.api.database import engine, init_db
from apps.api.routes import (
    admin,
    auth,
    automation,
    companies,
    funnel,
    leads,
    linkedin,
    mcp_keys,
    tasks,
    team,
    widgets,
)
from apps.api.routes import data as data_routes
from apps.api.routes import settings as settings_routes
from apps.api.services.companies import ensure_company_schema
from apps.api.services.company_migration import ensure_phase3_schema
from apps.api.services.linkedin import LinkedInError
from apps.api.session import DualKeySessionMiddleware

# Public API endpoints (everything else under /api/v1 requires a session)
PUBLIC_API_PATHS = {
    "/api/v1/auth/login",
    "/api/v1/auth/logout",
    "/api/v1/auth/me",
}
PUBLIC_WIDGET_PATH_RE = re.compile(r"^/api/v1/widgets/[^/]+/(config|submit)$")
API_KEY_PATH_PREFIXES = (
    "/api/v1/leads",
    "/api/v1/companies",
    "/api/v1/tasks",
    "/api/v1/funnel",
    "/api/v1/automation",
    "/api/v1/team",
)
API_KEY_EXACT_PATHS = ("/api/v1/mcp/verify",)


async def ensure_auth_schema():
    """Add the is_admin column to existing users tables (SQLite migration)."""
    if not settings.AUTH_ENABLED:
        return
    async with engine.begin() as conn:
        result = await conn.execute(text("PRAGMA table_info(users)"))
        columns = {row[1] for row in result.fetchall()}
        if columns and "is_admin" not in columns:
            await conn.execute(
                text("ALTER TABLE users ADD COLUMN is_admin BOOLEAN NOT NULL DEFAULT 0")
            )
        if columns and "must_change_password" not in columns:
            await conn.execute(
                text(
                    "ALTER TABLE users ADD COLUMN must_change_password "
                    "BOOLEAN NOT NULL DEFAULT 0"
                )
            )
            await conn.execute(text("UPDATE users SET must_change_password = 1 WHERE is_admin = 1"))
        mcp_columns_result = await conn.execute(text("PRAGMA table_info(mcp_api_keys)"))
        mcp_columns = {row[1] for row in mcp_columns_result.fetchall()}
        if mcp_columns and "scopes" not in mcp_columns:
            await conn.execute(
                text(
                    "ALTER TABLE mcp_api_keys ADD COLUMN scopes VARCHAR(200) "
                    "NOT NULL DEFAULT 'leads:read,leads:write'"
                )
            )


async def ensure_linkedin_schema():
    """Add baseline/history marker column to existing LinkedIn messages tables."""
    async with engine.begin() as conn:
        result = await conn.execute(text("PRAGMA table_info(linkedin_messages)"))
        columns = {row[1] for row in result.fetchall()}
        if columns and "is_history" not in columns:
            await conn.execute(
                text(
                    "ALTER TABLE linkedin_messages ADD COLUMN is_history "
                    "BOOLEAN NOT NULL DEFAULT 0"
                )
            )


async def ensure_lead_schema():
    """Add lead funnel columns to existing SQLite leads tables."""
    async with engine.begin() as conn:
        result = await conn.execute(text("PRAGMA table_info(leads)"))
        columns = {row[1] for row in result.fetchall()}
        if not columns:
            return
        if "owner" not in columns:
            await conn.execute(text("ALTER TABLE leads ADD COLUMN owner VARCHAR(120)"))
        if "next_action_date" not in columns:
            await conn.execute(text("ALTER TABLE leads ADD COLUMN next_action_date VARCHAR(10)"))
        if "next_message" not in columns:
            await conn.execute(text("ALTER TABLE leads ADD COLUMN next_message TEXT"))
        interaction_columns_result = await conn.execute(
            text("PRAGMA table_info(lead_interactions)")
        )
        interaction_columns = {row[1] for row in interaction_columns_result.fetchall()}
        if interaction_columns and "summary" not in interaction_columns:
            await conn.execute(text("ALTER TABLE lead_interactions ADD COLUMN summary TEXT"))
        await conn.execute(
            text(
                "UPDATE leads SET stage = 'PROPOSAL' "
                "WHERE stage IN ('NEGOTIATION', 'negotiation')"
            )
        )
        await conn.execute(
            text("UPDATE leads SET stage = 'LOST' " "WHERE stage IN ('ARCHIVED', 'archived')")
        )
        await conn.execute(
            text(
                "UPDATE leads SET owner = NULL "
                "WHERE owner IS NOT NULL AND owner != '' "
                "AND owner NOT IN (SELECT username FROM users WHERE is_active = 1)"
            )
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager."""
    # Startup
    await init_db()
    await ensure_auth_schema()
    await ensure_linkedin_schema()
    await ensure_lead_schema()
    await ensure_company_schema(engine)
    await ensure_phase3_schema(engine)
    yield
    # Shutdown


app = FastAPI(
    title="uPlay Leads API",
    description="AI-driven lead management and marketing automation system",
    version="0.1.0",
    lifespan=lifespan,
)


def is_public_path(path: str, method: str = "GET") -> bool:
    """Return True if the request path does not require authentication."""
    if not path.startswith("/api/v1/"):
        return True
    if path in PUBLIC_API_PATHS:
        return True
    if path == "/api/v1/settings" and method == "GET":
        return True
    return bool(PUBLIC_WIDGET_PATH_RE.match(path))


def has_valid_api_key(request) -> bool:
    """Allow scoped API access with the configured MCP API key."""
    api_key = settings.MCP_API_KEY
    if not api_key:
        return False
    path = request.url.path
    allowed = path in API_KEY_EXACT_PATHS or any(
        path == prefix or path.startswith(prefix + "/") for prefix in API_KEY_PATH_PREFIXES
    )
    if not allowed:
        return False
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        return False
    provided = header[7:].strip()
    return secrets.compare_digest(provided, api_key)


def has_extension_api_token(request) -> bool:
    """Let individual `adk_` tokens reach the LinkedIn routes for verification there."""
    path = request.url.path
    if not (path == "/api/v1/linkedin" or path.startswith("/api/v1/linkedin/")):
        return False
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        return False
    return header[7:].strip().startswith("adk_")


@app.exception_handler(LinkedInError)
async def linkedin_exception_handler(request, exc: LinkedInError):
    """Translate service guard errors into HTTP responses."""
    headers = {"Retry-After": "60"} if exc.status_code == 429 else None
    return JSONResponse({"detail": str(exc)}, status_code=exc.status_code, headers=headers)


@app.middleware("http")
async def require_authentication(request, call_next):
    """Require a valid session for protected API routes."""
    path = request.url.path
    if (
        request.method == "OPTIONS"
        or not settings.AUTH_ENABLED
        or is_public_path(path, request.method)
        or request.session.get("user_id")
        or has_valid_api_key(request)
        or has_extension_api_token(request)
    ):
        return await call_next(request)
    return JSONResponse({"detail": "Not authenticated"}, status_code=401)


def parse_previous_key_expiry(value: str):
    if not value or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(UTC).replace(tzinfo=None)
        return parsed
    except ValueError as exc:
        raise ValueError("SESSION_SECRET_KEY_PREVIOUS_EXPIRES_AT must be an ISO datetime") from exc


# Session middleware (dual-key signed cookie) and CORS (outermost so 401s get CORS headers)
app.add_middleware(
    DualKeySessionMiddleware,
    secret_key=settings.SESSION_SECRET_KEY,
    previous_secret_key=settings.SESSION_SECRET_KEY_PREVIOUS,
    previous_expires_at=parse_previous_key_expiry(settings.SESSION_SECRET_KEY_PREVIOUS_EXPIRES_AT),
    session_cookie=settings.SESSION_COOKIE_NAME,
    max_age=settings.SESSION_MAX_AGE,
    same_site="lax",
    https_only=settings.SESSION_COOKIE_SECURE,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(auth.router, prefix="/api/v1/auth", tags=["auth"])
app.include_router(admin.router, prefix="/api/v1/admin", tags=["admin"])
app.include_router(settings_routes.router, prefix="/api/v1/settings", tags=["settings"])
app.include_router(companies.router, prefix="/api/v1/companies", tags=["companies"])
app.include_router(data_routes.router, prefix="/api/v1/data", tags=["data"])
app.include_router(mcp_keys.router, prefix="/api/v1/mcp", tags=["mcp"])
app.include_router(team.router, prefix="/api/v1/team", tags=["team"])
app.include_router(leads.router, prefix="/api/v1/leads", tags=["leads"])
app.include_router(linkedin.router, prefix="/api/v1/linkedin", tags=["linkedin"])
app.include_router(tasks.router, prefix="/api/v1/tasks", tags=["tasks"])
app.include_router(funnel.router, prefix="/api/v1/funnel", tags=["funnel"])
app.include_router(automation.router, prefix="/api/v1/automation", tags=["automation"])
app.include_router(widgets.router, prefix="/api/v1/widgets", tags=["widgets"])

# Serve widget static files
STATIC_DIR = Path(__file__).resolve().parents[2] / "apps" / "widget" / "src"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

# Serve built frontend (SPA) when present
WEB_DIST = Path(__file__).resolve().parents[2] / "apps" / "web" / "dist"


NO_CACHE_HEADERS = {"Cache-Control": "no-store, no-cache, must-revalidate"}


@app.get("/")
async def root():
    """Root endpoint."""
    index = WEB_DIST / "index.html"
    if index.exists():
        return FileResponse(index, headers=NO_CACHE_HEADERS)
    return {
        "name": "uPlay Leads API",
        "version": "0.1.0",
        "status": "running",
    }


@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "healthy"}


if WEB_DIST.exists():
    assets_dir = WEB_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        target = WEB_DIST / full_path
        if full_path and target.is_file():
            return FileResponse(target)
        return FileResponse(WEB_DIST / "index.html", headers=NO_CACHE_HEADERS)
