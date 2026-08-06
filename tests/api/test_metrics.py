"""
Tests for the /metrics Prometheus scrape endpoint and metric instrumentation.

Covers:
  - GET /metrics returns HTTP 200
  - GET /metrics response Content-Type is Prometheus text format
  - dejavu_cache_hits_total appears in /metrics output after a mocked
    cache-hit request cycle through proxy_service
  - dejavu_cache_misses_total appears in /metrics output after a mocked
    cache-miss request cycle through proxy_service

Injection strategy:
  - Same dependency-override + module-level patch pattern as test_proxy.py.
  - Prometheus counters are process-global; we read the *delta* between
    before/after each request rather than asserting an absolute value, so
    tests are order-independent and don't interfere with each other.
  - No import from app.core or app.store.
"""

from __future__ import annotations

from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.api.proxy import _get_provider
from app.config import ApiSettings, get_settings
from app.main import app
from app.monitoring.metrics import cache_hits_total, cache_misses_total
from app.providers.base import BaseProvider, ProviderResponse

# ── Shared test settings ────────────────────────────────────────────────

_TEST_SETTINGS = ApiSettings(
    groq_api_key="test-key",
    redis_url="redis://localhost:6379",
    similarity_threshold_default=0.95,
    cache_ttl_default_seconds=86400,
    cache_ttl_short_seconds=3600,
    groq_cost_per_1k_tokens=0.0001,
)

_VALID_BODY: dict = {
    "model": "llama3-8b-8192",
    "messages": [{"role": "user", "content": "What is 2+2?"}],
}

_GOOD_RESPONSE = ProviderResponse(
    content="The answer is 4.",
    finish_reason="stop",
    is_error=False,
)


@dataclass
class _FakeCacheResult:
    """Minimal CacheResult stand-in matching the assumed interface."""

    hit: bool
    response: ProviderResponse | None
    similarity_score: float | None


@pytest.fixture(autouse=True)
def _override_settings():
    """Inject test settings for every test in this module."""
    app.dependency_overrides[get_settings] = lambda: _TEST_SETTINGS
    yield
    app.dependency_overrides.pop(get_settings, None)


@pytest.fixture()
def client() -> TestClient:
    """Return a TestClient with server exceptions surfaced."""
    return TestClient(app, raise_server_exceptions=True)


# ── /metrics endpoint contract ───────────────────────────────────────────


def test_metrics_endpoint_returns_200(client: TestClient) -> None:
    """GET /metrics must respond with HTTP 200."""
    response = client.get("/metrics")
    assert response.status_code == 200


def test_metrics_endpoint_content_type_is_prometheus_text(client: TestClient) -> None:
    """GET /metrics Content-Type must be the Prometheus text exposition format."""
    response = client.get("/metrics")
    # prometheus_client uses text/plain with version and charset params.
    assert "text/plain" in response.headers["content-type"]


def test_metrics_endpoint_body_is_not_empty(client: TestClient) -> None:
    """GET /metrics body must contain at least some metric output."""
    response = client.get("/metrics")
    assert len(response.text) > 0


# ── Metric names present in scrape output ───────────────────────────────


def test_metrics_output_contains_cache_hits_counter(client: TestClient) -> None:
    """dejavu_cache_hits_total must appear in the /metrics scrape output."""
    response = client.get("/metrics")
    assert "dejavu_cache_hits_total" in response.text


def test_metrics_output_contains_cache_misses_counter(client: TestClient) -> None:
    """dejavu_cache_misses_total must appear in the /metrics scrape output."""
    response = client.get("/metrics")
    assert "dejavu_cache_misses_total" in response.text


def test_metrics_output_contains_latency_histogram(client: TestClient) -> None:
    """dejavu_request_latency_seconds must appear in the /metrics scrape output."""
    response = client.get("/metrics")
    assert "dejavu_request_latency_seconds" in response.text


def test_metrics_output_contains_cost_savings_counter(client: TestClient) -> None:
    """dejavu_estimated_cost_savings_usd_total must appear in the /metrics output."""
    response = client.get("/metrics")
    assert "dejavu_estimated_cost_savings_usd_total" in response.text


def test_metrics_output_contains_cache_size_gauge(client: TestClient) -> None:
    """dejavu_cache_size_entries must appear in the /metrics scrape output."""
    response = client.get("/metrics")
    assert "dejavu_cache_size_entries" in response.text


# ── Counter increments after request cycles ─────────────────────────────


def test_cache_hit_increments_hits_counter(client: TestClient) -> None:
    """A cache-hit request cycle must increment dejavu_cache_hits_total by 1."""
    hits_before = cache_hits_total._value.get()  # type: ignore[attr-defined]

    hit_result = _FakeCacheResult(
        hit=True,
        response=ProviderResponse(content="Cached reply.", finish_reason="stop", is_error=False),
        similarity_score=0.97,
    )
    mock_provider = MagicMock(spec=BaseProvider)
    mock_provider.chat = AsyncMock(return_value=_GOOD_RESPONSE)
    app.dependency_overrides[_get_provider] = lambda: mock_provider

    try:
        with patch(
            "app.services.proxy_service._do_lookup",
            new=AsyncMock(return_value=hit_result),
        ), patch(
            "app.services.proxy_service._do_store",
            new=AsyncMock(return_value=None),
        ):
            response = client.post("/v1/chat/completions", json=_VALID_BODY)

        assert response.status_code == 200
        hits_after = cache_hits_total._value.get()  # type: ignore[attr-defined]
        assert hits_after == hits_before + 1.0
    finally:
        app.dependency_overrides.pop(_get_provider, None)


def test_cache_miss_increments_misses_counter(client: TestClient) -> None:
    """A cache-miss request cycle must increment dejavu_cache_misses_total by 1."""
    misses_before = cache_misses_total._value.get()  # type: ignore[attr-defined]

    miss_result = _FakeCacheResult(hit=False, response=None, similarity_score=None)
    mock_provider = MagicMock(spec=BaseProvider)
    mock_provider.chat = AsyncMock(return_value=_GOOD_RESPONSE)
    app.dependency_overrides[_get_provider] = lambda: mock_provider

    try:
        with patch(
            "app.services.proxy_service._do_lookup",
            new=AsyncMock(return_value=miss_result),
        ), patch(
            "app.services.proxy_service._do_store",
            new=AsyncMock(return_value=None),
        ):
            response = client.post("/v1/chat/completions", json=_VALID_BODY)

        assert response.status_code == 200
        misses_after = cache_misses_total._value.get()  # type: ignore[attr-defined]
        assert misses_after == misses_before + 1.0
    finally:
        app.dependency_overrides.pop(_get_provider, None)


def test_hit_counter_increments_visible_in_metrics_scrape(client: TestClient) -> None:
    """After a cache-hit cycle, /metrics must reflect the incremented hits counter."""
    hit_result = _FakeCacheResult(
        hit=True,
        response=ProviderResponse(content="Cached.", finish_reason="stop", is_error=False),
        similarity_score=0.98,
    )
    mock_provider = MagicMock(spec=BaseProvider)
    mock_provider.chat = AsyncMock(return_value=_GOOD_RESPONSE)
    app.dependency_overrides[_get_provider] = lambda: mock_provider

    try:
        with patch(
            "app.services.proxy_service._do_lookup",
            new=AsyncMock(return_value=hit_result),
        ), patch(
            "app.services.proxy_service._do_store",
            new=AsyncMock(return_value=None),
        ):
            client.post("/v1/chat/completions", json=_VALID_BODY)

        metrics_text = client.get("/metrics").text
        # The counter line must be present and non-zero.
        assert "dejavu_cache_hits_total" in metrics_text
        # Extract the value line (not a comment line) and confirm it is > 0.
        hit_lines = [
            line for line in metrics_text.splitlines()
            if line.startswith("dejavu_cache_hits_total") and not line.startswith("#")
        ]
        assert hit_lines, "dejavu_cache_hits_total value line not found in /metrics output"
        value = float(hit_lines[0].split()[-1])
        assert value > 0.0
    finally:
        app.dependency_overrides.pop(_get_provider, None)
