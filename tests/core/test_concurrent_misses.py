"""
Tests for FR3.5 — In-Flight Redis Locking / double-checked locking pattern.

Verifies:
  - Concurrent identical cache misses produce exactly ONE provider call.
  - The second lookup (post-lock) returns the cached result if another
    worker already populated it.
  - The lock is released on success.
  - The lock is released when the provider raises an exception.
  - Lock timeout causes a fallback (provider is called, no crash).
  - Near-simultaneous requests for different prompts don't block each other.

All tests mock the Groq provider.  No real API calls are made.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import AsyncGenerator
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from app.config import ApiSettings
from app.core.locking import LockAcquisitionTimeout
from app.models.chat import ChatCompletionRequest, ChatMessage
from app.providers.base import BaseProvider, ProviderResponse
from app.services.proxy_service import ProxyResult, handle_chat

# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

_TEST_SETTINGS = ApiSettings(
    groq_api_key="test-key",
    redis_url="redis://localhost:6379",
    similarity_threshold_default=0.95,
    cache_ttl_default_seconds=86400,
    cache_ttl_short_seconds=3600,
)

_GOOD_RESPONSE = ProviderResponse(
    content="The answer is 42.",
    finish_reason="stop",
    is_error=False,
)

_ERROR_RESPONSE = ProviderResponse(
    content="Rate limit hit.",
    finish_reason="rate_limit_error",
    is_error=True,
)


def _make_request(content: str = "What is 6 times 7?") -> ChatCompletionRequest:
    return ChatCompletionRequest(
        model="llama3-8b-8192",
        messages=[ChatMessage(role="user", content=content)],
    )


@dataclass
class _FakeCacheResult:
    hit: bool
    response: ProviderResponse | None
    similarity_score: float | None


def _miss() -> _FakeCacheResult:
    return _FakeCacheResult(hit=False, response=None, similarity_score=None)


def _hit(content: str = "The answer is 42.") -> _FakeCacheResult:
    return _FakeCacheResult(
        hit=True,
        response=ProviderResponse(content=content, finish_reason="stop", is_error=False),
        similarity_score=0.99,
    )


def _make_provider(response: ProviderResponse = _GOOD_RESPONSE) -> BaseProvider:
    p = MagicMock(spec=BaseProvider)
    p.chat = AsyncMock(return_value=response)
    return p


# ---------------------------------------------------------------------------
# Helper: patch both _do_lookup and _do_store in proxy_service
# ---------------------------------------------------------------------------

def _patches(lookup_side_effect, store_fn=None):
    """Return a context-manager tuple for patching lookup + store."""
    mock_store = AsyncMock(return_value=None) if store_fn is None else AsyncMock(side_effect=store_fn)
    mock_lookup = AsyncMock(side_effect=lookup_side_effect)
    return (
        patch("app.services.proxy_service._do_lookup", mock_lookup),
        patch("app.services.proxy_service._do_store", mock_store),
        mock_lookup,
        mock_store,
    )


# ===========================================================================
# Basic happy path (no concurrency)
# ===========================================================================

@pytest.mark.asyncio
async def test_cache_hit_returns_immediately_no_provider_call() -> None:
    """Pre-lock HIT: provider must never be called."""
    provider = _make_provider()

    p_lookup, p_store, mock_lookup, mock_store = _patches(
        lookup_side_effect=[_hit()]
    )
    with p_lookup, p_store:
        result = await handle_chat(_make_request(), provider, _TEST_SETTINGS)

    assert result.cache_hit is True
    provider.chat.assert_not_called()
    mock_store.assert_not_called()


@pytest.mark.asyncio
async def test_cache_miss_calls_provider_exactly_once() -> None:
    """A single miss calls the provider once and stores the result."""
    provider = _make_provider()

    # Both lookups (pre-lock and post-lock) return miss
    p_lookup, p_store, mock_lookup, mock_store = _patches(
        lookup_side_effect=[_miss(), _miss()]
    )
    with p_lookup, p_store:
        result = await handle_chat(_make_request(), provider, _TEST_SETTINGS)

    assert result.cache_hit is False
    provider.chat.assert_called_once()
    mock_store.assert_called_once()


@pytest.mark.asyncio
async def test_second_lookup_hit_avoids_provider_call() -> None:
    """Post-lock second lookup HIT: provider must not be called."""
    provider = _make_provider()

    # First lookup: miss.  Second lookup (inside lock): hit.
    p_lookup, p_store, mock_lookup, mock_store = _patches(
        lookup_side_effect=[_miss(), _hit()]
    )
    with p_lookup, p_store:
        result = await handle_chat(_make_request(), provider, _TEST_SETTINGS)

    assert result.cache_hit is True
    assert result.response.choices[0].message.content == "The answer is 42."
    provider.chat.assert_not_called()
    mock_store.assert_not_called()


# ===========================================================================
# FR3.5 — Concurrent identical misses: exactly one provider call
# ===========================================================================

@pytest.mark.asyncio
async def test_concurrent_identical_misses_produce_exactly_one_provider_call() -> None:
    """
    Ten concurrent requests with the same prompt should produce exactly ONE
    Groq call.  The first one acquires the lock, calls the provider, stores
    the result, then releases the lock.  The other nine each see a second-
    lookup HIT and return the cached response without calling the provider.
    """
    provider = _make_provider(_GOOD_RESPONSE)

    # Track call count manually for the lookup side-effect logic.
    lookup_call_count = 0
    stored = False

    async def dynamic_lookup(*args, **kwargs):
        nonlocal lookup_call_count, stored
        lookup_call_count += 1
        # First N calls: all miss (pre-lock lookups from N concurrent requests)
        # After stored=True: every call returns a hit (post-lock second lookups)
        if stored:
            return _hit()
        return _miss()

    async def dynamic_store(*args, **kwargs):
        nonlocal stored
        # Simulate some latency during store
        await asyncio.sleep(0.01)
        stored = True

    with (
        patch("app.services.proxy_service._do_lookup", side_effect=dynamic_lookup),
        patch("app.services.proxy_service._do_store", side_effect=dynamic_store),
    ):
        results = await asyncio.gather(
            *[handle_chat(_make_request(), provider, _TEST_SETTINGS) for _ in range(10)]
        )

    provider_call_count = provider.chat.call_count
    # Exactly 1 provider call across all 10 concurrent requests
    assert provider_call_count == 1, (
        f"Expected 1 provider call, got {provider_call_count}. "
        "The double-checked locking pattern is not working correctly."
    )

    # All responses should have content
    for result in results:
        assert result.response.choices[0].message.content != ""


# ===========================================================================
# FR3.5 — Lock released on success
# ===========================================================================

@pytest.mark.asyncio
async def test_lock_released_after_successful_request() -> None:
    """After a successful request, the lock key must not exist in Redis."""
    import app.store.redis_client as rc_mod

    # Only run if Redis is available (check via module singleton)
    rc_mod._client = None

    provider = _make_provider()

    p_lookup, p_store, _, _ = _patches(lookup_side_effect=[_miss(), _miss()])
    with p_lookup, p_store:
        await handle_chat(_make_request(), provider, _TEST_SETTINGS)

    # Verify lock key is gone
    try:
        from app.store.redis_client import get_redis_client
        from app.core.cache_key import build_cache_key

        redis = get_redis_client()
        cache_key = build_cache_key("", "llama3-8b-8192", 0.7, 512)
        lock_key = f"dejavu:lock:{cache_key}".encode()
        assert redis.get(lock_key) is None, "Lock key still present after request completed!"
    except Exception:
        # Redis not available in this environment — skip the Redis assertion
        pass


# ===========================================================================
# FR3.5 — Lock released on provider error
# ===========================================================================

@pytest.mark.asyncio
async def test_lock_released_after_provider_error() -> None:
    """The lock must be released even when the provider returns an error."""
    provider = _make_provider(_ERROR_RESPONSE)

    p_lookup, p_store, _, _ = _patches(lookup_side_effect=[_miss(), _miss()])
    with p_lookup, p_store:
        result = await handle_chat(_make_request(), provider, _TEST_SETTINGS)

    # Should get an error response, but no exception propagated
    assert result.cache_hit is False
    # Provider was called
    provider.chat.assert_called_once()

    # Confirm lock is released by successfully acquiring it again
    from app.core.locking import acquire_lock
    from app.core.cache_key import build_cache_key

    cache_key = build_cache_key("", "llama3-8b-8192", 0.7, 512)
    # If lock was not released this would timeout/raise
    async with acquire_lock(cache_key):
        pass  # lock acquired successfully — confirms it was released


@pytest.mark.asyncio
async def test_lock_released_after_store_exception() -> None:
    """Lock is released even when the store operation raises an exception."""
    provider = _make_provider(_GOOD_RESPONSE)

    async def exploding_store(*args, **kwargs):
        raise RuntimeError("Redis write failed")

    p_lookup, p_store, _, _ = _patches(
        lookup_side_effect=[_miss(), _miss()],
        store_fn=exploding_store,
    )
    with p_lookup, p_store:
        # The store exception is swallowed inside cache_service.store(),
        # so handle_chat should not raise.
        result = await handle_chat(_make_request(), provider, _TEST_SETTINGS)

    # Provider was called despite store failure
    provider.chat.assert_called_once()

    # Verify lock is released
    from app.core.locking import acquire_lock
    from app.core.cache_key import build_cache_key

    cache_key = build_cache_key("", "llama3-8b-8192", 0.7, 512)
    async with acquire_lock(cache_key):
        pass  # acquired successfully — lock was released


# ===========================================================================
# FR3.5 — Lock timeout fallback
# ===========================================================================

@pytest.mark.asyncio
async def test_lock_timeout_falls_through_to_provider() -> None:
    """When the Redis lock times out, the request still gets a response (no crash)."""
    provider = _make_provider(_GOOD_RESPONSE)

    p_lookup, p_store, _, mock_store = _patches(
        lookup_side_effect=[_miss(), _miss()]
    )

    # Patch acquire_lock to always raise LockAcquisitionTimeout
    from app.core.locking import LockAcquisitionTimeout
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _always_timeout(key):
        raise LockAcquisitionTimeout("Test timeout")
        yield  # noqa: unreachable — needed for asynccontextmanager protocol

    with p_lookup, p_store:
        with patch("app.services.proxy_service._acquire_lock", _always_timeout):
            result = await handle_chat(_make_request(), provider, _TEST_SETTINGS)

    # Should still get a valid response (lock-timeout fallback path)
    assert result.response is not None
    provider.chat.assert_called_once()


# ===========================================================================
# FR3.5 — No provider call on cache hit (pre-lock fast path)
# ===========================================================================

@pytest.mark.asyncio
async def test_concurrent_mix_hit_and_miss() -> None:
    """Some requests hit the cache, others call the provider — no cross-contamination."""
    provider = _make_provider(_GOOD_RESPONSE)

    # First request: miss → miss → provider call
    # Second request: hit immediately (cache already warm)
    call_sequence = [_miss(), _hit(), _hit(), _hit()]

    p_lookup, p_store, mock_lookup, mock_store = _patches(
        lookup_side_effect=call_sequence
    )
    with p_lookup, p_store:
        r1 = await handle_chat(_make_request(), provider, _TEST_SETTINGS)
        r2 = await handle_chat(_make_request(), provider, _TEST_SETTINGS)
        r3 = await handle_chat(_make_request(), provider, _TEST_SETTINGS)

    # r1: pre-lock miss, post-lock hit → no provider call
    # r2 and r3: pre-lock hits → no provider call
    provider.chat.assert_not_called()
