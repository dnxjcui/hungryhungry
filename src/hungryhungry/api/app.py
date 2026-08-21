"""Unified FastAPI application serving both the REST API and the React frontend.

Replaces the previous split architecture (Streamlit on port 8501 + a separate
Plaid Link FastAPI helper on port 8765) with a single server on port 8765.
The React SPA build is served as static files; any non-/api/ route falls
through to index.html for client-side routing.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)

app = FastAPI(title="HungryHungry API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",   # Vite dev server
        "https://localhost:8765",  # self (production)
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)

from hungryhungry.api.analytics_router import accounts_router, router as analytics_router
from hungryhungry.api.batch_router import router as batch_router
from hungryhungry.api.categories_router import router as categories_router, rules_router, merchants_router
from hungryhungry.api.institutions_router import router as institutions_router
from hungryhungry.api.plaid_link_router import router as plaid_link_router
from hungryhungry.api.sync_router import router as sync_router
from hungryhungry.api.receipts_router import router as receipts_router
from hungryhungry.api.transactions_router import router as transactions_router

app.include_router(analytics_router, prefix="/api")
app.include_router(accounts_router, prefix="/api")
app.include_router(sync_router, prefix="/api")
app.include_router(batch_router, prefix="/api")
app.include_router(categories_router, prefix="/api")
app.include_router(rules_router, prefix="/api")
app.include_router(merchants_router, prefix="/api")
app.include_router(transactions_router, prefix="/api")
app.include_router(receipts_router, prefix="/api")
app.include_router(institutions_router, prefix="/api")
app.include_router(plaid_link_router, prefix="/api")


# --- React SPA static serving ---

FRONTEND_DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"


@app.get("/api/health")
def health_check() -> dict:
    return {"status": "ok"}


def _mount_frontend() -> None:
    """Serves the React build from frontend/dist/ if it exists (production).
    In development, the Vite dev server proxies /api/ requests here instead."""
    if not FRONTEND_DIST.is_dir():
        logger.info("frontend/dist/ not found — running in API-only mode (use Vite dev server for the UI)")
        return

    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{path:path}", response_model=None)
    async def spa_fallback(request: Request, path: str) -> FileResponse | HTMLResponse:
        file_path = FRONTEND_DIST / path
        if path and file_path.is_file():
            return FileResponse(file_path)
        index = FRONTEND_DIST / "index.html"
        if index.is_file():
            return FileResponse(index)
        return HTMLResponse("<h1>Frontend not built</h1><p>Run: cd frontend && npm run build</p>")


_mount_frontend()
