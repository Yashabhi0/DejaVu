"""
Tests for POST /v1/chat/completions.

Covers:
  - Cache HIT: returns cached response without calling Groq, X-Cache: HIT
  - Cache MISS: calls Groq, stores result, X-Cache: MISS
  - Provider error: returns HTTP 502 without calling store
  - Streaming: response is chunked SSE, X-Cache: MISS

Injection strategy:
  - GroqProvider is replaced via app.dependency_overrides[_get_provider].
  - _do_lookup / _do_store are patched at the proxy_service module level
    (unittest.mock.patch) because they are plain async functions, not
    FastAPI dependencies.
  - No import from app.core or app.store — this phase has zero dependency
    on Person A's cache layer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import AsyncGenerator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.api.proxy import _get_provider
from app.config import ApiSettings, get_settings
from app.main import app
from app.models.chat import ChatCompletionRequest, ChatMessage
from app.providers.base import BaseProvider, ProviderResponse

# ── Shared test fixtures ────────────────────────────────────────────────

_TEST_SETTINGS = ApiSettings(
    groq_api_key="test-key",
    redis_url="redis://localhost:6379",
    similarity_threshold_default=0.95,
    cache_ttl_default_seconds=86400,
    cache_ttl_short_seconds=3600,
)

_VALID_REQUEST_BODY: dict = {
    "model": "llama3-8b-8192",
    "messages": [{"role": "user", "content": "What is 2+2?"}],
}

_GOOD_PROVIDER_RESPONSE = ProviderResponse(
    content="The answer is 4.",
    finish_reason="stop",
    is_error=False,
)

_ERROR_PROVIDER_RESPONSE = ProviderResponse(
    content="Groq rate limit hit",
    finish_reason="rate_limit_error",
    is_error=True,
)


@dataclass
class _FakeCacheResult:
    """Minimal stand-in for the CacheResult Person A will deliver."""

    hit: bool
    response: ProviderResponse | None
    similarity_score: float | None


def _make_mock_provider(response: ProviderResponse) -> BaseProvider:
    """Return a mock BaseProvider whose chat() resolves to the given response."""
    provider = MagicMock(spec=BaseProvider)
    provider.chat = AsyncMock(return_value=response)
    return provider


async def _noop_store(*args, **kwargs) -> None:  # noqa: ANN002
    """No-op async replacement for _do_store."""
    return None


# ── Fixtures ────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _override_settings():
    """Inject test settings for every test in this module."""
    app.dependency_overrides[get_settings] = lambda: _TEST_SETTINGS
    yield
    app.dependency_overrides.pop(get_settings, None)


@pytest.fixture()
def client() -> TestClient:
    """Return a TestClient; raise_server_exceptions=True so unexpected 500s fail loudly."""
    return TestClient(app, raise_server_exceptions=True)


# ── Test: cache HIT ──────────────────────────────────────────────────────


def test_cache_hit_returns_cached_response_without_calling_groq(client: TestClient) -> None:
    """When lookup returns a hit, Groq must not be called and X-Cache must be HIT."""
    hit_result = _FakeCacheResult(
        hit=True,
        response=ProviderResponse(
            content="Cached: the answer is 4.", finish_reason="stop", is_error=False
        ),
        similarity_score=0.98,
    )

    mock_provider = _make_mock_provider(_GOOD_PROVIDER_RESPONSE)
    app.dependency_overrides[_get_provider] = lambda: mock_provider

    try:
        with patch(
            "app.services.proxy_service._do_lookup", new=AsyncMock(return_value=hit_result)
        ), patch(
            "app.services.proxy_service._do_store", new=AsyncMock(side_effect=_noop_store)
        ):
            response = client.post("/v1/chat/completions", json=_VALID_REQUEST_BODY)

        assert response.status_code == 200
        body = response.json()
        assert body["cached"] is True
        assert body["choices"][0]["message"]["content"] == "Cached: the answer is 4."
        assert response.headers["x-cache"] == "HIT"
        mock_provider.chat.assert_not_called()
    finally:
        app.dependency_overrides.pop(_get_provider, None)


# ── Test: cache MISS ─────────────────────────────────────────────────────


def test_cache_miss_calls_groq_then_stores(client: TestClient) -> None:
    """On a miss, Groq must be called and store must be called exactly once."""
    miss_result = _FakeCacheResult(hit=False, response=None, similarity_score=None)

    mock_provider = _make_mock_provider(_GOOD_PROVIDER_RESPONSE)
    mock_store = AsyncMock(side_effect=_noop_store)
    app.dependency_overrides[_get_provider] = lambda: mock_provider

    try:
        with patch(
            "app.services.proxy_service._do_lookup", new=AsyncMock(return_value=miss_result)
        ), patch("app.services.proxy_service._do_store", new=mock_store):
            response = client.post("/v1/chat/completions", json=_VALID_REQUEST_BODY)

        assert response.status_code == 200
        body = response.json()
        assert body["cached"] is False
        assert body["choices"][0]["message"]["content"] == "The answer is 4."
        assert response.headers["x-cache"] == "MISS"
        mock_provider.chat.assert_called_once()
        mock_store.assert_called_once()
    finally:
        app.dependency_overrides.pop(_get_provider, None)


# ── Test: no cache service available ────────────────────────────────────


def test_miss_when_cache_unavailable_calls_groq_and_returns_200(client: TestClient) -> None:
    """When _do_lookup returns None (cache unavailable), Groq is still called."""
    mock_provider = _make_mock_provider(_GOOD_PROVIDER_RESPONSE)
    app.dependency_overrides[_get_provider] = lambda: mock_provider

    try:
        with patch(
            "app.services.proxy_service._do_lookup", new=AsyncMock(return_value=None)
        ), patch(
            "app.services.proxy_service._do_store", new=AsyncMock(side_effect=_noop_store)
        ):
            response = client.post("/v1/chat/completions", json=_VALID_REQUEST_BODY)

        assert response.status_code == 200
        mock_provider.chat.assert_called_once()
    finally:
        app.dependency_overrides.pop(_get_provider, None)


# ── Test: provider error → 502 ───────────────────────────────────────────


def test_provider_error_returns_502_without_calling_store(client: TestClient) -> None:
    """A provider error must produce HTTP 502 and must never call cache store."""
    miss_result = _FakeCacheResult(hit=False, response=None, similarity_score=None)

    mock_provider = _make_mock_provider(_ERROR_PROVIDER_RESPONSE)
    mock_store = AsyncMock(side_effect=_noop_store)
    app.dependency_overrides[_get_provider] = lambda: mock_provider

    try:
        with patch(
            "app.services.proxy_service._do_lookup", new=AsyncMock(return_value=miss_result)
        ), patch("app.services.proxy_service._do_store", new=mock_store):
            response = client.post("/v1/chat/completions", json=_VALID_REQUEST_BODY)

        assert response.status_code == 502
        body = response.json()
        assert "error" in body
        assert "rate limit" in body["error"].lower()
        mock_store.assert_not_called()
    finally:
        app.dependency_overrides.pop(_get_provider, None)


# ── Test: streaming response ─────────────────────────────────────────────


def test_streaming_response_is_chunked_sse(client: TestClient) -> None:
    """stream=True must return a chunked SSE response with X-Cache: MISS."""
    stream_chunks = ["Hello", ", ", "world", "!"]

    async def _fake_stream(request, provider, settings) -> AsyncGenerator[str, None]:
        async def _gen():
            for chunk in stream_chunks:
                yield chunk
        return _gen()

    app.dependency_overrides[_get_provider] = lambda: _make_mock_provider(_GOOD_PROVIDER_RESPONSE)

    try:
        with patch("app.api.proxy.handle_chat_stream", side_effect=_fake_stream):
            response = client.post(
                "/v1/chat/completions",
                json={**_VALID_REQUEST_BODY, "stream": True},
            )

        assert response.status_code == 200
        assert "text/event-stream" in response.headers["content-type"]
        assert response.headers["x-cache"] == "MISS"

        # Collect all SSE lines and confirm the chunks appear as data: lines.
        lines = response.text.splitlines()
        data_lines = [l for l in lines if l.startswith("data: ")]
        # Each chunk becomes one data: line, plus the terminal [DONE].
        assert any(chunk in line for chunk in stream_chunks for line in data_lines)
        assert "data: [DONE]" in lines
    finally:
        app.dependency_overrides.pop(_get_provider, None)


# ── Test: request validation ─────────────────────────────────────────────


def test_empty_messages_returns_422(client: TestClient) -> None:
    """Pydantic validation must reject requests with an empty messages array."""
    response = client.post(
        "/v1/chat/completions",
        json={"model": "llama3-8b-8192", "messages": []},
    )
    assert response.status_code == 422


def test_missing_model_returns_422(client: TestClient) -> None:
    """Pydantic validation must reject requests missing the required model field."""
    response = client.post(
        "/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "hi"}]},
    )
    assert response.status_code == 422
