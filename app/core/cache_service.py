"""Semantic cache service — lookup and store orchestration (FR2, FR3).

Single responsibility: coordinate embedding generation, similarity search,
distributed locking, response validation, and vector storage.

Stage 3 additions (FR3.1–FR3.5):
  FR3.1  classify_ttl() is called before every store; TTL flows into
         vector_store.store_entry().
  FR3.2  invalidate_by_key() and invalidate_all() delete entries from the
         vector store; used by the admin API.
  FR3.3  The effective threshold is read from the ThresholdPolicy singleton
         so admin GET/SET changes take immediate effect.
  FR3.4  ThresholdPolicy.effective_threshold() applies deterministic
         per-request adjustments before every cache lookup.
  FR3.5  handle_chat (in proxy_service) now performs double-checked locking;
         lookup() is kept simple and is called from both the pre-lock and
         post-lock positions.

Public API:
    lookup(prompt, system_prompt, model, temperature, max_tokens) -> CacheResult
    store(prompt, response, metadata)  -> None
    invalidate_by_key(cache_key)       -> bool   (FR3.2)
    invalidate_all()                   -> int    (FR3.2)
    threshold_test(prompt, candidate_threshold, model) -> ThresholdTestResult
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from app.core.cache_key import build_cache_key
from app.core.embeddings import embed_text
from app.core.locking import LockAcquisitionTimeout, acquire_lock
from app.core.normalization import normalize_text
from app.core.similarity import find_cache_hit
from app.core.validation import is_cacheable
from app.providers.base import ProviderResponse
from app.store.vector_store import (
    delete_all_entries,
    delete_entry,
    increment_hit_count,
    store_entry,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CacheResult:
    """Result of a cache lookup operation."""

    hit: bool
    response: ProviderResponse | None  # None on miss
    similarity_score: float | None     # None on miss


@dataclass(frozen=True)
class ThresholdTestResult:
    """Result of an admin threshold test."""

    would_hit: bool
    best_similarity_score: float | None
    matched_prompt_preview: str | None


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _get_settings():
    """Lazy import of ApiSettings singleton (avoids circular imports in tests)."""
    from app.config import get_settings
    return get_settings()


def _get_policy():
    """Lazy import of ThresholdPolicy singleton (avoids circular imports)."""
    from app.core.threshold_policy import get_policy
    return get_policy()


def _get_effective_threshold(prompt: str) -> float:
    """Return the adaptive similarity threshold for *prompt* (FR3.3 + FR3.4).

    Falls back to the ApiSettings default when the ThresholdPolicy singleton
    has not been initialised (e.g. during legacy tests that don't call
    init_policy()).
    """
    try:
        policy = _get_policy()
        settings = _get_settings()
        return policy.effective_threshold(
            prompt,
            default_ttl=settings.cache_ttl_default_seconds,
            short_ttl=settings.cache_ttl_short_seconds,
        )
    except RuntimeError:
        # Policy not initialised — fall back to configured default.
        return _get_settings().similarity_threshold_default


def _classify_ttl(prompt: str) -> int:
    """Return the TTL (seconds) for caching a response to *prompt* (FR3.1)."""
    from app.core.ttl_classifier import classify_ttl

    settings = _get_settings()
    return classify_ttl(
        prompt,
        default_ttl=settings.cache_ttl_default_seconds,
        short_ttl=settings.cache_ttl_short_seconds,
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _get_previous_index_name() -> str | None:
    """Return configured previous index name for dual-index lookup (FR6.2)."""
    import os
    try:
        settings = _get_settings()
        if settings.previous_cache_index_name:
            return settings.previous_cache_index_name
        if settings.previous_embedding_model_version:
            v_slug = settings.previous_embedding_model_version.replace("-", "_")
            return f"dejavu_cache_{v_slug}"
    except Exception:
        pass
    return os.environ.get("PREVIOUS_CACHE_INDEX_NAME")


async def lookup(
    prompt: str,
    system_prompt: str | None,
    model: str,
    temperature: float | None,
    max_tokens: int | None,
) -> CacheResult:
    """Look up the cache for a semantically similar prompt.

    Uses the adaptive threshold from ThresholdPolicy (FR3.3 + FR3.4) and dual-index lookup (FR6.2).
    """
    from app.store.vector_store import query_top_k_dual
    
    # Step 1: Normalise and embed the prompt.
    normalized = normalize_text(prompt)
    embedding = embed_text(normalized)

    # Step 2: Determine effective threshold (base + adaptive delta).
    threshold = _get_effective_threshold(prompt)

    # Step 3: Search for top-k similar entries (dual-index lookup if configured).
    prev_index_name = _get_previous_index_name()
    candidates = query_top_k_dual(embedding, k=5, previous_index_name=prev_index_name)
    
    best_result = candidates[0] if candidates else None
    best_similarity_score = best_result["score"] if best_result else None

    if best_result is None or best_result["score"] < threshold:
        logger.info(
            "Cache MISS: best_similarity=%.4f threshold=%.4f for prompt=%s...",
            best_similarity_score or 0.0,
            threshold,
            prompt[:40],
        )
        return CacheResult(hit=False, response=None, similarity_score=best_similarity_score)

    # Step 4: Cache HIT — increment hit counter and reconstruct ProviderResponse.
    cache_key = best_result["cache_key"]
    response_text = best_result["response_text"]
    score = best_result["score"]
    input_tokens = best_result.get("input_tokens")
    output_tokens = best_result.get("output_tokens")

    increment_hit_count(cache_key)

    logger.info(
        "Cache HIT: score=%.4f threshold=%.4f tokens=%d/%d cache_key=%s... prompt=%s...",
        score,
        threshold,
        input_tokens or 0,
        output_tokens or 0,
        cache_key[:16],
        prompt[:40],
    )

    cached_response = ProviderResponse(
        content=response_text,
        finish_reason="stop",
        is_error=False,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )
    return CacheResult(hit=True, response=cached_response, similarity_score=score)


async def store(
    prompt: str,
    response: ProviderResponse,
    metadata: dict,
    _skip_lock: bool = False,
) -> None:
    """Store a provider response in the cache.

    Args:
        prompt:      The user's query text (same as used for lookup).
        response:    The ProviderResponse returned by the provider.
        metadata:    Request context containing:
            - system_prompt (str | None)
            - model (str)
            - temperature (float | None)
            - max_tokens (int | None)
            - similarity_threshold (float)  # informational only
        _skip_lock:  Internal flag.  Set to True when the caller (e.g.
                     proxy_service.handle_chat) already holds the Redis lock
                     for this cache key — avoids a reentrant deadlock.
                     Default False means store() acquires its own lock, which
                     is correct for direct callers (streaming path, tests).

    Returns:
        None. Logs on success or failure; never raises (cache errors are
        non-fatal).
    """
    # Step 1: Validate the response is cacheable.
    if not is_cacheable(response):
        logger.info("Response not cacheable: skipping store for prompt=%s...", prompt[:40])
        return

    # Step 2: Compute cache key and embedding.
    system_prompt = metadata.get("system_prompt") or ""
    model = metadata["model"]
    temperature = metadata.get("temperature") or 0.7
    max_tokens = metadata.get("max_tokens") or 512

    cache_key = build_cache_key(system_prompt, model, temperature, max_tokens)
    normalized = normalize_text(prompt)
    embedding = embed_text(normalized)

    # Step 3: Classify TTL (FR3.1).
    ttl = _classify_ttl(prompt)

    if _skip_lock:
        # Already inside the proxy_service lock — write directly.
        _do_store_entry(
            cache_key, embedding, response.content, prompt, ttl,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
        )
        return

    # Step 4: Acquire distributed lock to prevent duplicate writes.
    try:
        async with acquire_lock(cache_key):
            logger.debug("Lock acquired for store: cache_key=%s...", cache_key[:16])
            _do_store_entry(
                cache_key, embedding, response.content, prompt, ttl,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
            )
    except LockAcquisitionTimeout:
        logger.info(
            "Lock timeout on store: cache_key=%s... (another process likely stored it)",
            cache_key[:16],
        )
    except Exception as exc:
        logger.error("Lock acquisition failed on store: %s", exc)


def _do_store_entry(
    cache_key: str,
    embedding: list,
    response_content: str,
    prompt: str,
    ttl: int,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
) -> None:
    """Internal: write entry to vector store. Errors are logged, never raised."""
    try:
        store_entry(
            cache_key=cache_key,
            embedding=embedding,
            response_text=response_content,
            original_prompt=prompt,
            ttl_seconds=ttl,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        logger.info(
            "Cache STORED: cache_key=%s... ttl=%ds tokens=%d/%d prompt=%s...",
            cache_key[:16],
            ttl,
            input_tokens or 0,
            output_tokens or 0,
            prompt[:40],
        )
    except Exception as exc:
        logger.error(
            "Failed to store cache entry: cache_key=%s... error=%s",
            cache_key[:16],
            exc,
        )


# ---------------------------------------------------------------------------
# FR3.2 — Cache Invalidation
# ---------------------------------------------------------------------------


async def invalidate_by_key(cache_key: str) -> bool:
    """Delete a single cache entry by its exact cache_key (FR3.2).

    Args:
        cache_key: The deterministic key as returned by build_cache_key().

    Returns:
        True if the entry existed and was deleted, False if not found.
    """
    try:
        deleted = delete_entry(cache_key)
        if deleted:
            logger.info("Cache entry invalidated: cache_key=%s...", cache_key[:16])
        else:
            logger.info(
                "Cache invalidate: key not found: cache_key=%s...", cache_key[:16]
            )
        return deleted
    except Exception as exc:
        logger.error(
            "Failed to invalidate cache entry: cache_key=%s... error=%s",
            cache_key[:16],
            exc,
        )
        raise


async def invalidate_all() -> int:
    """Delete every entry in the cache index (FR3.2).

    Returns:
        Number of entries deleted (best-effort).
    """
    try:
        count = delete_all_entries()
        logger.info("Full cache invalidation completed: %d entries deleted", count)
        return count
    except Exception as exc:
        logger.error("Failed to clear cache: %s", exc)
        raise


# ---------------------------------------------------------------------------
# Admin threshold test (FR3.3 helper)
# ---------------------------------------------------------------------------


async def threshold_test(
    prompt: str,
    candidate_threshold: float,
    model: str | None = None,
) -> ThresholdTestResult:
    """Test a similarity threshold against the live cache index.

    Runs a cache lookup at *candidate_threshold* (bypassing the ThresholdPolicy
    adaptive adjustment) and reports what would happen.

    Args:
        prompt:               The query prompt to test.
        candidate_threshold:  The threshold to evaluate (0.0–1.0).
        model:                Optional model ID (informational; not used for
                              filtering because the vector index is not model-
                              segmented in Stage 3).

    Returns:
        ThresholdTestResult with would_hit, best_similarity_score, preview.
    """
    normalized = normalize_text(prompt)
    embedding = embed_text(normalized)

    from app.store.vector_store import query_top_k

    candidates = query_top_k(embedding, k=5)

    if not candidates:
        return ThresholdTestResult(
            would_hit=False,
            best_similarity_score=None,
            matched_prompt_preview=None,
        )

    best = candidates[0]
    best_score = best["score"]
    would_hit = best_score >= candidate_threshold
    preview = best.get("original_prompt", "")
    if preview:
        preview = preview[:120] + ("..." if len(preview) > 120 else "")

    logger.info(
        "threshold_test: candidate=%.4f best_score=%.4f would_hit=%s model=%s",
        candidate_threshold,
        best_score,
        would_hit,
        model,
    )

    return ThresholdTestResult(
        would_hit=would_hit,
        best_similarity_score=best_score,
        matched_prompt_preview=preview or None,
    )


# ---------------------------------------------------------------------------
# Legacy alias (kept for Stage 1/2 back-compat)
# FR3.2: the old invalidate() stub is superseded; but we keep the name for
# any existing callers so they don't crash — they now get a real no-op that
# logs a deprecation notice.
# ---------------------------------------------------------------------------


async def invalidate(
    prefix: str | None = None,
    tag: str | None = None,
    model: str | None = None,
    system_prompt_hash: str | None = None,
) -> None:
    """Legacy invalidation stub — kept for Stage 1/2 back-compat.

    This was a Phase 6 stub.  Stage 3 introduces the more direct
    ``invalidate_by_key()`` and ``invalidate_all()`` functions.
    Existing admin.py route still calls this; it is a no-op for now
    and will be wired properly in Stage 6.
    """
    logger.info(
        "invalidate() (legacy): prefix=%s tag=%s model=%s system_prompt_hash=%s",
        prefix,
        tag,
        model,
        system_prompt_hash,
    )
