"""
Admin routes (FR3.2, FR3.3, FR7.3).

Stage 3 adds:
  FR3.2  DELETE /admin/cache/entry/{cache_key}  — invalidate a single entry
         DELETE /admin/cache                    — clear the entire cache
  FR3.3  GET    /admin/threshold               — read current threshold
         PUT    /admin/threshold               — update threshold at runtime

Existing (Stage 1/2 legacy, kept for back-compat):
  POST   /admin/cache/invalidate              — legacy tag/model/prefix invalidation (Phase 6)
  POST   /admin/cache/threshold-test          — test a threshold against live cache

Single responsibility: accept validated admin requests, delegate to
cache_service / ThresholdPolicy, and return shaped responses.
No cache logic lives here.

Authentication: Stage 3 endpoints intentionally have NO authentication
(that belongs to Stage 6).  The legacy routes retain their require_admin_session
guard.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException

from app.auth.google_oauth import require_admin_session
from app.models.admin import (
    # Stage 1/2 legacy
    InvalidateRequest,
    InvalidateResponse,
    ThresholdTestRequest,
    ThresholdTestResponse,
    # Stage 3 — FR3.2
    InvalidateByKeyResponse,
    ClearCacheResponse,
    # Stage 3 — FR3.3
    ThresholdResponse,
    ThresholdUpdateRequest,
    ThresholdUpdateResponse,
    # Stage 5 — Migration
    DropIndexResponse,
    MigrationRunRequest,
    MigrationRunResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin_session)],
)

# ── Cache service imports ───────────────────────────────────────────────
try:
    from app.core.cache_service import invalidate as _cache_invalidate
    from app.core.cache_service import threshold_test as _cache_threshold_test
    from app.core.cache_service import invalidate_by_key as _cache_invalidate_by_key
    from app.core.cache_service import invalidate_all as _cache_invalidate_all

    _CACHE_AVAILABLE = True
except ImportError:
    _cache_invalidate = None          # type: ignore[assignment]
    _cache_threshold_test = None      # type: ignore[assignment]
    _cache_invalidate_by_key = None   # type: ignore[assignment]
    _cache_invalidate_all = None      # type: ignore[assignment]
    _CACHE_AVAILABLE = False
    logger.warning(
        "app.core.cache_service not found — admin cache operations unavailable."
    )

# ── ThresholdPolicy imports ─────────────────────────────────────────────
try:
    from app.core.threshold_policy import get_policy as _get_policy

    _POLICY_AVAILABLE = True
except ImportError:
    _get_policy = None  # type: ignore[assignment]
    _POLICY_AVAILABLE = False
    logger.warning(
        "app.core.threshold_policy not found — threshold endpoints unavailable."
    )


# ===========================================================================
# FR3.2 — Cache invalidation (no auth, Stage 3)
# ===========================================================================


@router.delete(
    "/cache/entry/{cache_key}",
    response_model=InvalidateByKeyResponse,
    summary="(FR3.2) Invalidate a single cache entry by its exact cache key",
)
async def invalidate_cache_entry(cache_key: str) -> InvalidateByKeyResponse:
    """Delete a specific cached response.  Returns deleted=False if the key was not found."""
    if not _CACHE_AVAILABLE or _cache_invalidate_by_key is None:
        raise HTTPException(status_code=503, detail="Cache service is not available.")

    try:
        deleted = await _cache_invalidate_by_key(cache_key)
    except Exception as exc:
        logger.error("Cache entry invalidation failed: %s", exc)
        raise HTTPException(status_code=500, detail=f"Invalidation failed: {exc}") from exc

    return InvalidateByKeyResponse(deleted=deleted, cache_key=cache_key)


@router.delete(
    "/cache",
    response_model=ClearCacheResponse,
    summary="(FR3.2) Clear the entire cache",
)
async def clear_cache() -> ClearCacheResponse:
    """Remove every entry from the cache.  Returns the count of deleted entries."""
    if not _CACHE_AVAILABLE or _cache_invalidate_all is None:
        raise HTTPException(status_code=503, detail="Cache service is not available.")

    try:
        count = await _cache_invalidate_all()
    except Exception as exc:
        logger.error("Full cache clear failed: %s", exc)
        raise HTTPException(status_code=500, detail=f"Cache clear failed: {exc}") from exc

    return ClearCacheResponse(deleted_count=count, status="cache_cleared")


# ===========================================================================
# FR3.3 — Threshold GET / SET (no auth, Stage 3)
# ===========================================================================


@router.get(
    "/threshold",
    response_model=ThresholdResponse,
    summary="(FR3.3) Get the current similarity threshold",
)
async def get_threshold() -> ThresholdResponse:
    """Return the similarity threshold currently in use for cache lookups."""
    if not _POLICY_AVAILABLE or _get_policy is None:
        raise HTTPException(status_code=503, detail="Threshold policy is not available.")

    try:
        policy = _get_policy()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return ThresholdResponse(threshold=policy.base_threshold)


@router.put(
    "/threshold",
    response_model=ThresholdUpdateResponse,
    summary="(FR3.3) Update the similarity threshold at runtime",
)
async def update_threshold(body: ThresholdUpdateRequest) -> ThresholdUpdateResponse:
    """Update the similarity threshold.  Takes effect immediately for all subsequent lookups.

    Persists the value to Redis so other workers converge without a restart.
    """
    if not _POLICY_AVAILABLE or _get_policy is None:
        raise HTTPException(status_code=503, detail="Threshold policy is not available.")

    try:
        policy = _get_policy()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    previous = policy.base_threshold

    try:
        await policy.set_threshold(body.threshold)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Best-effort Redis persistence (multi-worker sync).
    await policy.persist_to_redis()

    logger.info(
        "Threshold updated via admin API: %.4f → %.4f", previous, body.threshold
    )
    return ThresholdUpdateResponse(previous=previous, current=policy.base_threshold)


# ===========================================================================
# Legacy Stage 1/2 routes (keep intact — require admin session)
# ===========================================================================


@router.post(
    "/cache/invalidate",
    response_model=InvalidateResponse,
    summary="(Legacy) Invalidate cache entries by prefix, tag, model, or system-prompt hash",
)
async def invalidate_cache(
    body: InvalidateRequest,
) -> InvalidateResponse:
    """Legacy broad-brush invalidation (Phase 6 full implementation pending)."""
    if not _CACHE_AVAILABLE or _cache_invalidate is None:
        raise HTTPException(status_code=503, detail="Cache service is not available yet.")

    logger.info(
        "Admin cache invalidate requested: prefix=%s tag=%s model=%s system_prompt_hash=%s",
        body.prefix,
        body.tag,
        body.model,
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
    summary="(Legacy) Test a similarity threshold against the live cache index",
)
async def threshold_test(
    body: ThresholdTestRequest,
) -> ThresholdTestResponse:
    """Test a candidate threshold against the live cache without changing it."""
    if not _CACHE_AVAILABLE or _cache_threshold_test is None:
        raise HTTPException(status_code=503, detail="Cache service is not available yet.")

    logger.info(
        "Admin threshold-test requested: candidate_threshold=%.4f model=%s",
        body.candidate_threshold,
        body.model,
    )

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


# ===========================================================================
# Stage 5 — Migration Endpoints (FR6.1–FR6.5)
# ===========================================================================


@router.post(
    "/migration/run",
    response_model=MigrationRunResponse,
    summary="(FR6.1-FR6.5) Run embedding version migration and re-embedding",
)
async def execute_migration(body: MigrationRunRequest) -> MigrationRunResponse:
    """Scan old index for valuable entries (hit_count >= min_hit_count), re-embed with current model, store in new index."""
    from app.services.migration_service import run_migration

    try:
        res = run_migration(
            old_index_name=body.old_index_name,
            min_hit_count=body.min_hit_count,
            drop_old_index_after=body.drop_old_index_after,
        )
        return MigrationRunResponse(**res)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.error("Migration failed: %s", exc)
        raise HTTPException(status_code=500, detail=f"Migration failed: {exc}") from exc


@router.delete(
    "/migration/index/{index_name}",
    response_model=DropIndexResponse,
    summary="(FR6.5) Atomic old-index drop",
)
async def drop_old_index_endpoint(index_name: str) -> DropIndexResponse:
    """Safely drop a specified old index and purge its prefixed keys. Refuses to drop current active index."""
    from app.store.vector_store import drop_index_and_keys

    try:
        dropped = drop_index_and_keys(index_name)
        if not dropped:
            raise HTTPException(status_code=404, detail=f"Index '{index_name}' not found or already deleted.")
        return DropIndexResponse(status="dropped", dropped_index=index_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.error("Drop index failed: %s", exc)
        raise HTTPException(status_code=500, detail=f"Drop index failed: {exc}") from exc

