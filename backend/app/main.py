"""FastAPI application entry point."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import config
from .api import companies, documents, financials, investigations

app = FastAPI(
    title="FinSight",
    description="Financial Intelligence Engine - long-context financial research over NVIDIA SEC filings.",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

for router in (companies.router, documents.router, financials.router, investigations.router):
    app.include_router(router)

# Serve the built frontend when it exists (production mode).
_dist: Path = config.FRONTEND_DIR / "dist"


def _spa_file(path: str) -> Path | None:
    """A real file inside the built frontend, or None.

    The requested path is resolved and must stay inside ``_dist``: without
    this check a path such as ``../../backend/app/config.py`` would serve
    source code outside the frontend build.
    """
    if not path:
        return None
    root = _dist.resolve()
    candidate = (root / path).resolve()
    if candidate.is_file() and candidate.is_relative_to(root):
        return candidate
    return None


if _dist.exists():
    assets = _dist / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        return FileResponse(_spa_file(path) or _dist / "index.html")
