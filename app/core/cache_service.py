"""Semantic cache service -- lookup and store orchestration (FR2, FR3).

Single responsibility: coordinate embedding generation, similarity search,
distributed locking, response validation, and vector storage. This is the
only public interface for cache operations.

Public API:
    - lookup(prompt, system_prompt, model, temperature, max_tokens) -> CacheResult
    - store(prompt, response, metadata) -> None
    - invalidate(prefix, tag, model, system_prompt_hash) -> None (stub for Phase 6)
    - threshold_test(prompt, candidate_threshold, model) -> ThresholdTestResult (stub for Phase 6)
"""

import logging
from dataclasses import dataclass

from app.core.cache_key import build_cache_key
from app.core.embeddings import embed_text
from app.core.locking import LockAcquisitionTimeout, acquire_lock
from app.core.normalization import normalize_text
from app.core.similarity import find_cache_hit
from app.core.validation import is_cacheable
from app.providers.base import ProviderResponse
from app.store.vector_store import increment_hit_count, store_entry

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CacheResult:
    """Result of a cache lookup operation."""

    hit: bool
    response: ProviderResponse | None  # None on miss
    similarity_score: float | None  # None on miss


@dataclass(frozen=True)
class ThresholdTestResult:
    """Result of an admin threshold test (Phase 6 stub)."""

    would_hit: bool
    best_similarity_score: float | None
    matched_prompt_preview: str | None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def lookup(
    prompt: str,
    system_prompt: str | None,
    model: str,
    temperature: float | None,
    max_tokens: int | None,
) -> CacheResult:
    """Look up the cache for a semantically similar prompt.

    Args:
        prompt: The user's query text (last "user" role message).
        system_prompt: The system-role message, if any.
        model: Model ID (e.g. "llama3-8b-8192").
        temperature: Sampling temperature (nullable).
        max_tokens: Max tokens to generate (nullable).

    Returns:
        CacheResult with hit=True if a match was found, False otherwise.
        On hit, includes the cached ProviderResponse and the similarity score.
    """
    # Step 1: Normalize and embed the prompt.
    normalized = normalize_text(prompt)
    embedding = embed_text(normalized)

    # Step 2: Search for similar cached entries.
    result = find_cache_hit(embedding)

    if result is None:
        logger.info("Cache MISS: no similar entry found for prompt=%s...", prompt[:40])
        return CacheResult(hit=False, response=None, similarity_score=None)

    # Step 3: Cache HIT — increment hit counter and reconstruct ProviderResponse.
    cache_key = result["cache_key"]
    response_text = result["response_text"]
    score = result["score"]

    increment_hit_count(cache_key)

    logger.info(
        "Cache HIT: score=%.4f cache_key=%s... prompt=%s...",
        score,
        cache_key[:16],
        prompt[:40],
    )

    # Reconstruct a ProviderResponse from the cached text.
    cached_response = ProviderResponse(
        content=response_text,
        finish_reason="stop",
        is_error=False,
    )

    return CacheResult(hit=True, response=cached_response, similarity_score=score)


async def store(
    prompt: str,
    response: ProviderResponse,
    metadata: dict,
) -> None:
    """Store a provider response in the cache (with distributed locking).

    Args:
        prompt: The user's query text (same as used for lookup).
        response: The ProviderResponse returned by the provider.
        metadata: Request context containing:
            - system_prompt (str | None)
            - model (str)
            - temperature (float | None)
            - max_tokens (int | None)
            - similarity_threshold (float)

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

    # Step 3: Acquire distributed lock to prevent duplicate writes.
    try:
        async with acquire_lock(cache_key):
            logger.info("Lock acquired for cache_key=%s...", cache_key[:16])

            # Store the entry in the vector store.
            try:
                store_entry(
                    cache_key=cache_key,
                    embedding=embedding,
                    response_text=response.content,
                    original_prompt=prompt,
                )
                logger.info(
                    "Cache STORED: cache_key=%s... prompt=%s...",
                    cache_key[:16],
                    prompt[:40],
                )
            except Exception as exc:
                # Vector store errors are non-fatal; log and continue.
                logger.error(
                    "Failed to store cache entry: cache_key=%s... error=%s",
                    cache_key[:16],
                    exc,
                )

    except LockAcquisitionTimeout:
        # Another process is already storing this key; skip duplicate write.
        logger.info(
            "Lock timeout on store: cache_key=%s... (another process likely stored it)",
            cache_key[:16],
        )
    except Exception as exc:
        # Lock-related errors are non-fatal.
        logger.error("Lock acquisition failed on store: %s", exc)


# ---------------------------------------------------------------------------
# Admin operations (Phase 6 stubs)
# ---------------------------------------------------------------------------


async def invalidate(
    prefix: str | None = None,
    tag: str | None = None,
    model: str | None = None,
    system_prompt_hash: str | None = None,
) -> None:
    """Invalidate cache entries by targeting criteria (Phase 6 stub).

    Args:
        prefix: Key prefix to match.
        tag: Tag to match.
        model: Model ID to match.
        system_prompt_hash: System prompt hash to match.

    Returns:
        None. This is a stub; full implementation in Phase 6.
    """
    logger.warning(
        "invalidate() called but not yet implemented: prefix=%s tag=%s model=%s system_prompt_hash=%s",
        prefix,
        tag,
        model,
        system_prompt_hash,
    )
    # TODO: Implement using redisvl SearchIndex.drop_by_filter() or similar.


async def threshold_test(
    prompt: str,
    candidate_threshold: float,
    model: str | None = None,
) -> ThresholdTestResult:
    """Test a similarity threshold against the live cache index (Phase 6 stub).

    Args:
        prompt: The query prompt to test.
        candidate_threshold: The threshold to evaluate (0.0–1.0).
        model: Optional model ID to restrict the test.

    Returns:
        ThresholdTestResult indicating whether the threshold would produce
        a hit, the best similarity score, and a preview of the matched prompt.
    """
    logger.warning(
        "threshold_test() called but not yet implemented: prompt=%s... candidate_threshold=%.4f model=%s",
        prompt[:40],
        candidate_threshold,
        model,
    )
    # TODO: Implement by calling find_cache_hit with the candidate threshold.
    return ThresholdTestResult(
        would_hit=False,
        best_similarity_score=None,
        matched_prompt_preview=None,
    )
