"""
FastAPI app entrypoint -- mounts all routers.

Single responsibility: construct the FastAPI application instance,
register routers, and expose it for Uvicorn to serve. No business
logic lives here; all behaviour belongs in the respective api/ modules.
"""

from __future__ import annotations

import logging
import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import make_asgi_app

from app.api import admin, auth, health, proxy

logger = logging.getLogger(__name__)

app = FastAPI(
    title="Déjà Vu — Semantic Cache Proxy",
    description=(
        "A drop-in Groq/OpenAI-compatible proxy that serves repeated "
        "semantically-equivalent prompts from a local vector cache."
    ),
    version="0.1.0",
)


@app.on_event("startup")
async def _startup() -> None:
    """Initialise runtime singletons and vector index on server startup (FR3.3)."""
    try:
        from app.store.vector_store import create_index_if_not_exists

        create_index_if_not_exists()
        logger.info("Vector index ready.")
    except Exception as exc:
        logger.warning("Vector index startup init failed (non-fatal): %s", exc)

    try:
        from app.config import get_settings
        from app.core.threshold_policy import init_policy

        settings = get_settings()
        policy = init_policy(settings.similarity_threshold_default)
        # Load any persisted override from Redis (best-effort; never blocks startup).
        await policy.load_from_redis()
        logger.info(
            "ThresholdPolicy ready: base_threshold=%.4f", policy.base_threshold
        )
    except Exception as exc:
        # Never crash startup over optional policy initialisation.
        logger.warning("ThresholdPolicy startup init failed (non-fatal): %s", exc)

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
    allow_methods=["POST", "GET", "PUT", "DELETE", "OPTIONS"],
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
