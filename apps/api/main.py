"""FastAPI application for AntLeads."""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from apps.api.config import settings
from apps.api.database import init_db
from apps.api.routes import automation, funnel, leads, tasks, widgets


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager."""
    # Startup
    await init_db()
    yield
    # Shutdown
    pass


app = FastAPI(
    title="AntLeads API",
    description="AI-driven lead management and marketing automation system",
    version="0.1.0",
    lifespan=lifespan,
)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(leads.router, prefix="/api/v1/leads", tags=["leads"])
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
        "name": "AntLeads API",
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
