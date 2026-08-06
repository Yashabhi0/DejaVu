"""
Orchestration layer for the semantic cache proxy (FR2).

Single responsibility: coordinate cache lookup, provider call, response
shaping, and cache storage. All branching logic for hit/miss/error lives
here — no business logic belongs in the route layer.

─────────────────────────────────────────────────────────────────────────
INTERFACE ASSUMPTION (confirm with Person A before merging):

  from app.core.cache_service import lookup, store

  async def lookup(
      prompt: str,
      system_prompt: str | None,
      model: str,
      temperature: float | None,
      max_tokens: int | None,
  ) -> CacheResult:
      ...

  async def store(
      prompt: str,
      response: ProviderResponse,
      metadata: dict,
  ) -> None:
      ...

  @dataclass
  class CacheResult:
      hit: bool
      response: ProviderResponse | None   # None on miss
      similarity_score: float | None      # None on miss

If the actual signature differs, update the _do_lookup() and _do_store()
wrappers below — the rest of this module stays unchanged.
─────────────────────────────────────────────────────────────────────────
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
    request_latency_seconds,
)
from app.providers.base import BaseProvider, ProviderResponse

logger = logging.getLogger(__name__)

# ── Cache service import ────────────────────────────────────────────────
# Imported at runtime once Person A delivers app/core/cache_service.py.
# Until then, the module is referenced only inside _do_lookup/_do_store
# so import errors surface clearly at call time, not at module load.
try:
    from app.core.cache_service import lookup as _cache_lookup  # type: ignore[import]
    from app.core.cache_service import store as _cache_store  # type: ignore[import]

    _CACHE_AVAILABLE = True
except ImportError:
    # Names must be bound even on import failure so unittest.mock.patch can
    # replace them in tests. Wrappers guard on _CACHE_AVAILABLE before calling.
    _cache_lookup = None  # type: ignore[assignment]
    _cache_store = None  # type: ignore[assignment]
    _CACHE_AVAILABLE = False
    logger.warning(
        "app.core.cache_service not found — cache lookup/store disabled until Person A delivers it."
    )


# ── Internal result type ────────────────────────────────────────────────


@dataclass(frozen=True)
class ProxyResult:
    """Return value of handle_chat(): the shaped response plus cache metadata."""

    response: ChatCompletionResponse
    cache_hit: bool


# ── Cache wrappers ──────────────────────────────────────────────────────


def _extract_prompt(request: ChatCompletionRequest) -> str:
    """Return the last user-role message content as the lookup prompt."""
    for msg in reversed(request.messages):
        if msg.role == "user":
            return msg.content
    # Fall back to the full concatenated content if no user turn found.
    return " ".join(m.content for m in request.messages)


def _extract_system_prompt(request: ChatCompletionRequest) -> str | None:
    """Return the first system message content, or None if absent."""
    for msg in request.messages:
        if msg.role == "system":
            return msg.content
    return None


async def _do_lookup(request: ChatCompletionRequest, settings: ApiSettings):  # type: ignore[return]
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
    """Delegate to cache_service.store() with request metadata."""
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
    )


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
        usage=None,  # token counts arrive in Phase 3 when Groq returns them
        cached=cached,
    )


# ── Public API ──────────────────────────────────────────────────────────


async def handle_chat(
    request: ChatCompletionRequest,
    provider: BaseProvider,
    settings: ApiSettings,
) -> ProxyResult:
    """Orchestrate cache lookup → provider call → store → shaped response."""
    _t0 = time.perf_counter()

    # ── 1. Cache lookup ──────────────────────────────────────────────
    cache_result = await _do_lookup(request, settings)

    if cache_result is not None and cache_result.hit and cache_result.response is not None:
        _latency = time.perf_counter() - _t0
        logger.info(
            "Cache HIT for model=%s similarity=%.4f",
            request.model,
            cache_result.similarity_score or 0.0,
        )
        # ── Instrumentation: hit path ────────────────────────────────
        cache_hits_total.inc()
        request_latency_seconds.labels(outcome="hit").observe(_latency)
        # Cost saving = tokens in cached response * per-token rate.
        # Token count is estimated from character length when usage data is absent.
        _content = cache_result.response.content
        _estimated_tokens = max(1, len(_content) // 4)  # ~4 chars per token
        _saving = (_estimated_tokens / 1000.0) * settings.groq_cost_per_1k_tokens
        estimated_cost_savings_total.inc(_saving)
        # ── End instrumentation ──────────────────────────────────────
        return ProxyResult(
            response=_shape_response(cache_result.response, request.model, cached=True),
            cache_hit=True,
        )

    logger.info("Cache MISS for model=%s — forwarding to provider", request.model)

    # ── 2. Provider call ─────────────────────────────────────────────
    provider_response: ProviderResponse = await provider.chat(request)

    if provider_response.is_error:
        logger.error(
            "Provider error [%s]: %s", provider_response.finish_reason, provider_response.content
        )
        # ── Instrumentation: error path (counts as miss, no store) ───
        _latency = time.perf_counter() - _t0
        cache_misses_total.inc()
        request_latency_seconds.labels(outcome="miss").observe(_latency)
        # ── End instrumentation ──────────────────────────────────────
        # Return the error result without storing; route layer converts to 502.
        return ProxyResult(
            response=_shape_response(provider_response, request.model, cached=False),
            cache_hit=False,
        )

    # ── 3. Store (never cache errors) ───────────────────────────────
    await _do_store(request, provider_response, settings)

    # ── Instrumentation: miss path ───────────────────────────────────
    _latency = time.perf_counter() - _t0
    cache_misses_total.inc()
    request_latency_seconds.labels(outcome="miss").observe(_latency)
    # ── End instrumentation ──────────────────────────────────────────

    return ProxyResult(
        response=_shape_response(provider_response, request.model, cached=False),
        cache_hit=False,
    )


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
                # Detect error sentinel emitted by groq_provider on SDK failure.
                if chunk.startswith("[ERROR:"):
                    is_error = True
                    finish_reason = chunk[7 : chunk.index("]")]  # extract tag
                yield chunk
        finally:
            # Store fires regardless of whether the client stayed connected.
            if not is_error:
                full_content = "".join(accumulated)
                completed = ProviderResponse(
                    content=full_content,
                    finish_reason=finish_reason,
                    is_error=False,
                )
                # Schedule as a fire-and-forget task so the generator can close.
                asyncio.ensure_future(_do_store(request, completed, settings))
            else:
                logger.warning(
                    "Streaming provider error (%s) — response not stored.", finish_reason
                )

    return _generate()
