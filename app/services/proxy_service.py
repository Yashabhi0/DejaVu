"""
Orchestration layer for the semantic cache proxy (FR2, FR3.5).

Single responsibility: coordinate cache lookup, provider call, response
shaping, and cache storage. All branching logic for hit/miss/error lives
here — no business logic belongs in the route layer.

FR3.5 — In-Flight Redis Locking:
  The miss path now uses a double-checked locking pattern to ensure that
  concurrent identical requests produce exactly ONE Groq call:

  1. Initial cache lookup.
  2. HIT  → return immediately (no lock needed).
  3. MISS → acquire a deterministic Redis lock for this request identity.
  4. Second lookup (inside the lock) — another worker may have just
     populated the cache while we waited for the lock.
  5. If the second lookup is a HIT → return the cached response.
  6. Otherwise → call the provider.
  7. Validate the response (is_cacheable).
  8. Store with the TTL chosen by the TTL classifier (FR3.1).
  9. Release the lock in a finally block (always, even on provider error).
 10. Return the response.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from typing import AsyncGenerator

from app.config import ApiSettings
from app.models.chat import (
    ChatCompletionChoice,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatMessage,
    UsageStats,
)
from app.monitoring.metrics import (
    cache_hits_total,
    cache_misses_total,
    estimated_cost_savings_total,
    llm_cost_usd_total,
    llm_input_tokens_total,
    llm_output_tokens_total,
    llm_requests_total,
    near_miss_total,
    request_latency_seconds,
    similarity_score_histogram,
)
from app.core.pricing import calculate_cost_usd
from app.monitoring.near_miss_logger import record_lookup_outcome
from app.providers.base import BaseProvider, ProviderResponse

logger = logging.getLogger(__name__)

# ── Cache service import ────────────────────────────────────────────────
try:
    from app.core.cache_service import lookup as _cache_lookup
    from app.core.cache_service import store as _cache_store

    _CACHE_AVAILABLE = True
except ImportError:
    _cache_lookup = None  # type: ignore[assignment]
    _cache_store = None   # type: ignore[assignment]
    _CACHE_AVAILABLE = False
    logger.warning(
        "app.core.cache_service not found — cache lookup/store disabled."
    )

# ── Locking import ─────────────────────────────────────────────────────
try:
    from app.core.locking import LockAcquisitionTimeout, acquire_lock as _acquire_lock

    _LOCKING_AVAILABLE = True
except ImportError:
    _acquire_lock = None  # type: ignore[assignment]
    LockAcquisitionTimeout = Exception  # type: ignore[assignment,misc]
    _LOCKING_AVAILABLE = False
    logger.warning(
        "app.core.locking not found — concurrent-miss protection disabled."
    )


# ── Internal result type ────────────────────────────────────────────────


@dataclass(frozen=True)
class ProxyResult:
    """Return value of handle_chat(): the shaped response plus cache metadata."""

    response: ChatCompletionResponse
    cache_hit: bool


# ── Prompt extraction helpers ───────────────────────────────────────────


def _extract_prompt(request: ChatCompletionRequest) -> str:
    """Return the last user-role message content as the lookup prompt."""
    for msg in reversed(request.messages):
        if msg.role == "user":
            return msg.content
    return " ".join(m.content for m in request.messages)


def _extract_system_prompt(request: ChatCompletionRequest) -> str | None:
    """Return the first system message content, or None if absent."""
    for msg in request.messages:
        if msg.role == "system":
            return msg.content
    return None


# ── Cache wrappers ──────────────────────────────────────────────────────


async def _do_lookup(request: ChatCompletionRequest, settings: ApiSettings):
    """Delegate to cache_service.lookup() with the extracted prompt fields."""
    if not _CACHE_AVAILABLE:
        return None
    return await _cache_lookup(
        prompt=_extract_prompt(request),
        system_prompt=_extract_system_prompt(request),
        model=request.model,
        temperature=request.temperature,
        max_tokens=request.max_tokens,
    )


async def _do_store(
    request: ChatCompletionRequest,
    provider_response: ProviderResponse,
    settings: ApiSettings,
) -> None:
    """Delegate to cache_service.store() with request metadata.

    Passes _skip_lock=True because this is always called from inside the
    Redis lock acquired by handle_chat() (FR3.5). Avoids a reentrant deadlock.
    """
    if not _CACHE_AVAILABLE:
        return
    await _cache_store(
        prompt=_extract_prompt(request),
        response=provider_response,
        metadata={
            "system_prompt": _extract_system_prompt(request),
            "model": request.model,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "similarity_threshold": settings.similarity_threshold_default,
        },
        _skip_lock=True,
    )


# ── Lock-key derivation ─────────────────────────────────────────────────


async def _do_store_unlocked(
    request: ChatCompletionRequest,
    provider_response: ProviderResponse,
    settings: ApiSettings,
) -> None:
    """Like _do_store but lets cache_service.store() acquire its own lock.

    Used by the streaming path where no outer lock is held.
    """
    if not _CACHE_AVAILABLE:
        return
    await _cache_store(
        prompt=_extract_prompt(request),
        response=provider_response,
        metadata={
            "system_prompt": _extract_system_prompt(request),
            "model": request.model,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "similarity_threshold": settings.similarity_threshold_default,
        },
        _skip_lock=False,
    )


# ── Lock-key derivation ─────────────────────────────────────────────────


def _lock_key_for(request: ChatCompletionRequest) -> str:
    """Derive a deterministic lock key from the request's cache identity.

    Uses the same inputs as build_cache_key() so the lock key is aligned
    with the cache namespace — requests that would share a cache entry
    compete for the same lock.
    """
    from app.core.cache_key import build_cache_key

    system_prompt = _extract_system_prompt(request) or ""
    model = request.model
    temperature = request.temperature if request.temperature is not None else 0.7
    max_tokens = request.max_tokens if request.max_tokens is not None else 512
    return build_cache_key(system_prompt, model, temperature, max_tokens)


# ── Response shaping ────────────────────────────────────────────────────


def _shape_response(
    provider_response: ProviderResponse,
    model: str,
    cached: bool = False,
    completion_id: str | None = None,
) -> ChatCompletionResponse:
    """Build a ChatCompletionResponse from a ProviderResponse."""
    return ChatCompletionResponse(
        id=completion_id or f"chatcmpl-{uuid.uuid4().hex[:12]}",
        created=int(time.time()),
        model=model,
        choices=[
            ChatCompletionChoice(
                index=0,
                message=ChatMessage(role="assistant", content=provider_response.content),
                finish_reason=provider_response.finish_reason,
            )
        ],
        usage=None,
        cached=cached,
    )


# ── Public API ──────────────────────────────────────────────────────────


async def handle_chat(
    request: ChatCompletionRequest,
    provider: BaseProvider,
    settings: ApiSettings,
) -> ProxyResult:
    """Orchestrate cache lookup → lock → second lookup → provider → store.

    Implements the FR3.5 double-checked locking pattern to guarantee that
    concurrent identical cache misses produce exactly one provider call.
    """
    _t0 = time.perf_counter()

    # ── 1. Initial cache lookup (pre-lock, hot path) ─────────────────
    cache_result = await _do_lookup(request, settings)

    if cache_result is not None and cache_result.hit and cache_result.response is not None:
        _latency = time.perf_counter() - _t0
        logger.info(
            "Cache HIT (pre-lock) for model=%s similarity=%.4f",
            request.model,
            cache_result.similarity_score or 0.0,
        )
        _record_hit(cache_result, settings, _latency, request.model)
        return ProxyResult(
            response=_shape_response(cache_result.response, request.model, cached=True),
            cache_hit=True,
        )

    logger.info("Cache MISS for model=%s — acquiring lock", request.model)
    
    # ── Record near-miss if applicable (FR4.3) ──────────────────────
    if cache_result is not None and cache_result.similarity_score is not None:
        # We had a similarity score but it didn't meet the threshold
        threshold = settings.similarity_threshold_default
        record_lookup_outcome(
            best_similarity_score=cache_result.similarity_score,
            was_hit=False,
            hit_threshold=threshold,
        )
        similarity_score_histogram.observe(cache_result.similarity_score)

    # ── 2. MISS path: acquire Redis lock (FR3.5) ─────────────────────
    if _LOCKING_AVAILABLE and _acquire_lock is not None:
        lock_key = _lock_key_for(request)
        try:
            async with _acquire_lock(lock_key):
                return await _locked_miss_path(request, provider, settings, _t0)
        except LockAcquisitionTimeout:
            # Lock timed out — re-check cache first in case lock holder just populated it.
            logger.warning(
                "Lock acquisition timed out for model=%s — re-checking cache before provider fallback",
                request.model,
            )
            timeout_result = await _do_lookup(request, settings)
            if (
                timeout_result is not None
                and timeout_result.hit
                and timeout_result.response is not None
            ):
                _latency = time.perf_counter() - _t0
                logger.info(
                    "Cache HIT (post-lock-timeout) for model=%s similarity=%.4f",
                    request.model,
                    timeout_result.similarity_score or 0.0,
                )
                _record_hit(timeout_result, settings, _latency, request.model)
                return ProxyResult(
                    response=_shape_response(timeout_result.response, request.model, cached=True),
                    cache_hit=True,
                )

            return await _direct_provider_call(request, provider, settings, _t0)
    else:
        # Locking not available (test stub / import failure) — call directly.
        return await _direct_provider_call(request, provider, settings, _t0)


async def _locked_miss_path(
    request: ChatCompletionRequest,
    provider: BaseProvider,
    settings: ApiSettings,
    t0: float,
) -> ProxyResult:
    """Execute the critical section after acquiring the Redis lock (FR3.5 steps 4–9).

    The lock ensures only one coroutine/worker runs this path at a time for
    the same cache identity.
    """
    # ── 3. Second lookup inside the lock ─────────────────────────────
    # Another worker may have populated the cache while we were waiting.
    second_result = await _do_lookup(request, settings)

    if (
        second_result is not None
        and second_result.hit
        and second_result.response is not None
    ):
        _latency = time.perf_counter() - t0
        logger.info(
            "Cache HIT (post-lock / second lookup) for model=%s similarity=%.4f",
            request.model,
            second_result.similarity_score or 0.0,
        )
        _record_hit(second_result, settings, _latency, request.model)
        return ProxyResult(
            response=_shape_response(second_result.response, request.model, cached=True),
            cache_hit=True,
        )

    # ── 4. Call the provider ──────────────────────────────────────────
    return await _direct_provider_call(request, provider, settings, t0, store=True)


async def _direct_provider_call(
    request: ChatCompletionRequest,
    provider: BaseProvider,
    settings: ApiSettings,
    t0: float,
    *,
    store: bool = True,
) -> ProxyResult:
    """Call the provider and optionally store the result in the cache.

    This is called both from the locked path (store=True) and as the
    lock-timeout fallback (store=True, but without the duplicate guarantee).
    """
    provider_response: ProviderResponse = await provider.chat(request)

    if provider_response.is_error:
        logger.error(
            "Provider error [%s]: %s",
            provider_response.finish_reason,
            provider_response.content,
        )
        _latency = time.perf_counter() - t0
        llm_requests_total.inc()  # Track the failed request
        cache_misses_total.inc()
        request_latency_seconds.labels(outcome="miss").observe(_latency)
        return ProxyResult(
            response=_shape_response(provider_response, request.model, cached=False),
            cache_hit=False,
        )

    # ── 5. Store the result (with TTL from FR3.1, inside lock) ───────
    if store:
        try:
            await _do_store(request, provider_response, settings)
        except Exception as exc:
            # Store errors are non-fatal: log, release lock, return response.
            logger.error("Error during cache store (non-fatal): %s", exc)

    _latency = time.perf_counter() - t0
    
    # Track LLM usage metrics for cache misses
    llm_requests_total.inc()
    if provider_response.input_tokens is not None:
        llm_input_tokens_total.inc(provider_response.input_tokens)
    if provider_response.output_tokens is not None:
        llm_output_tokens_total.inc(provider_response.output_tokens)
    
    # Track actual cost
    cost = calculate_cost_usd(
        request.model,
        provider_response.input_tokens,
        provider_response.output_tokens,
    )
    if cost > 0:
        llm_cost_usd_total.inc(cost)
    
    cache_misses_total.inc()
    request_latency_seconds.labels(outcome="miss").observe(_latency)

    return ProxyResult(
        response=_shape_response(provider_response, request.model, cached=False),
        cache_hit=False,
    )


# ── Metrics helpers ─────────────────────────────────────────────────────


def _record_hit(cache_result, settings: ApiSettings, latency: float, model: str) -> None:
    """Increment hit-path Prometheus counters and calculate cost savings."""
    cache_hits_total.inc()
    request_latency_seconds.labels(outcome="hit").observe(latency)
    
    # Use actual token counts from cached entry if available
    response = cache_result.response
    input_tokens = response.input_tokens
    output_tokens = response.output_tokens
    
    if input_tokens is not None and output_tokens is not None:
        # Calculate actual cost that would have been incurred
        saved_cost = calculate_cost_usd(model, input_tokens, output_tokens)
    else:
        # Fallback: estimate tokens from response content length
        _content = response.content
        _estimated_tokens = max(1, len(_content) // 4)
        # Use simple pricing estimate: 0.59 per 1M input + 0.79 per 1M output
        saved_cost = (_estimated_tokens / 1_000_000.0) * (0.59 + 0.79)
    
    estimated_cost_savings_total.inc(saved_cost)


# ── Streaming path (unchanged from Stage 2) ────────────────────────────


async def handle_chat_stream(
    request: ChatCompletionRequest,
    provider: BaseProvider,
    settings: ApiSettings,
) -> AsyncGenerator[str, None]:
    """
    Yield SSE-formatted chunks to the client while accumulating the full
    response server-side, then call cache_service.store() in a finally
    block so storage fires even when the client disconnects mid-stream.
    """
    accumulated: list[str] = []
    finish_reason: str = "stop"
    is_error: bool = False

    async def _generate() -> AsyncGenerator[str, None]:
        nonlocal finish_reason, is_error
        try:
            async for chunk in provider.chat_stream(request):
                accumulated.append(chunk)
                if chunk.startswith("[ERROR:"):
                    is_error = True
                    finish_reason = chunk[7 : chunk.index("]")]
                yield chunk
        finally:
            if not is_error:
                full_content = "".join(accumulated)
                completed = ProviderResponse(
                    content=full_content,
                    finish_reason=finish_reason,
                    is_error=False,
                )
                await _do_store_unlocked(request, completed, settings)

    return _generate()
