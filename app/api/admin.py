"""
Admin routes: /admin/cache/invalidate, /admin/cache/threshold-test (FR3, FR7.3).

Single responsibility: accept validated admin requests, delegate to
cache_service functions, and return shaped responses. No cache logic
lives here.

─────────────────────────────────────────────────────────────────────────
AUTH NOTE: Both routes are currently UNAUTHENTICATED.
Google OAuth protection (FR7.3) will be added in Phase 6.
Do not add any auth logic to this file before that phase.
─────────────────────────────────────────────────────────────────────────
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException

from app.models.admin import (
    InvalidateRequest,
    InvalidateResponse,
    ThresholdTestRequest,
    ThresholdTestResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["admin"])

# ── Cache service import ────────────────────────────────────────────────
# Mirrors the guarded import pattern from proxy_service.py.
# Replace with a hard import once Person A delivers app/core/cache_service.py.
try:
    from app.core.cache_service import invalidate as _cache_invalidate  # type: ignore[import]
    from app.core.cache_service import threshold_test as _cache_threshold_test  # type: ignore[import]

    _CACHE_AVAILABLE = True
except ImportError:
    # Names must be bound even on import failure so unittest.mock.patch can
    # replace them in tests. Routes guard on _CACHE_AVAILABLE before calling.
    _cache_invalidate = None  # type: ignore[assignment]
    _cache_threshold_test = None  # type: ignore[assignment]
    _CACHE_AVAILABLE = False
    logger.warning(
        "app.core.cache_service not found — admin cache operations unavailable "
        "until Person A delivers it."
    )


# ── Route handlers ──────────────────────────────────────────────────────


@router.post(
    "/cache/invalidate",
    response_model=InvalidateResponse,
    summary="Invalidate cache entries by prefix, tag, model, or system-prompt hash",
)
async def invalidate_cache(body: InvalidateRequest) -> InvalidateResponse:
    """Invoke cache invalidation for the supplied targeting criteria."""
    if not _CACHE_AVAILABLE:
        raise HTTPException(
            status_code=503,
            detail="Cache service is not available yet.",
        )

    # Log criteria only — never log prompt content here (may be sensitive).
    logger.info(
        "Admin cache invalidate requested: prefix=%s tag=%s model=%s system_prompt_hash=%s",
        body.prefix,
        body.tag,
        body.model,
        # Hash is safe to log; it is not reversible to the original prompt.
        body.system_prompt_hash,
    )

    await _cache_invalidate(
        prefix=body.prefix,
        tag=body.tag,
        model=body.model,
        system_prompt_hash=body.system_prompt_hash,
    )

    return InvalidateResponse(
        status="invalidation_requested",
        criteria={
            "prefix": body.prefix,
            "tag": body.tag,
            "model": body.model,
            "system_prompt_hash": body.system_prompt_hash,
        },
    )


@router.post(
    "/cache/threshold-test",
    response_model=ThresholdTestResponse,
    summary="Test a similarity threshold against the live cache index",
)
async def threshold_test(body: ThresholdTestRequest) -> ThresholdTestResponse:
    """Run a threshold test against the cache index and return hit/miss prediction."""
    if not _CACHE_AVAILABLE:
        raise HTTPException(
            status_code=503,
            detail="Cache service is not available yet.",
        )

    logger.info(
        "Admin threshold-test requested: candidate_threshold=%.4f model=%s",
        body.candidate_threshold,
        body.model,
    )

    # FIXME: signature to be confirmed with Person A.
    # Current assumption: cache_service.threshold_test(prompt, candidate_threshold, model)
    # returns an object with fields: would_hit, best_similarity_score, matched_prompt_preview.
    # Update the keyword arguments below once the actual signature is confirmed.
    result = await _cache_threshold_test(
        prompt=body.prompt,
        candidate_threshold=body.candidate_threshold,
        model=body.model,
    )

    return ThresholdTestResponse(
        would_hit=result.would_hit,
        best_similarity_score=result.best_similarity_score,
        matched_prompt_preview=result.matched_prompt_preview,
    )
