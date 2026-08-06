"""
FastAPI app entrypoint -- mounts all routers.

Single responsibility: construct the FastAPI application instance,
register routers, and expose it for Uvicorn to serve. No business
logic lives here; all behaviour belongs in the respective api/ modules.
"""

from __future__ import annotations

from fastapi import FastAPI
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

app.include_router(health.router)
app.include_router(proxy.router)
app.include_router(admin.router)
app.include_router(auth.router)

# Mount Prometheus metrics scrape endpoint.
# Uses prometheus_client's ASGI app directly — no custom route logic needed.
_metrics_app = make_asgi_app()
app.mount("/metrics", _metrics_app)
