"""
FastAPI app entrypoint -- mounts all routers.

Single responsibility: construct the FastAPI application instance,
register routers, and expose it for Uvicorn to serve. No business
logic lives here; all behaviour belongs in the respective api/ modules.
"""

from __future__ import annotations

import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import make_asgi_app

from app.api import admin, auth, health, proxy

app = FastAPI(
    title="Déjà Vu — Semantic Cache Proxy",
    description=(
        "A drop-in Groq/OpenAI-compatible proxy that serves repeated "
        "semantically-equivalent prompts from a local vector cache."
    ),
    version="0.1.0",
)

# CORS — allow the Vite dev-server (or deployed frontend) to call the API.
# Origin is configurable via FRONTEND_ORIGIN in .env (default localhost:5173).
# Read directly from the environment here rather than going through the full
# ApiSettings validator, which requires GROQ_API_KEY and REDIS_URL to be set —
# those are not available at module-import time during the test suite.
_frontend_origin = os.getenv("FRONTEND_ORIGIN", "http://localhost:5173")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[_frontend_origin],
    allow_credentials=True,
    allow_methods=["POST", "GET", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
    expose_headers=["X-Cache"],   # required so the browser can read X-Cache
)

app.include_router(health.router)
app.include_router(proxy.router)
app.include_router(admin.router)
app.include_router(auth.router)

# Mount Prometheus metrics scrape endpoint.
# Uses prometheus_client's ASGI app directly — no custom route logic needed.
_metrics_app = make_asgi_app()
app.mount("/metrics", _metrics_app)
