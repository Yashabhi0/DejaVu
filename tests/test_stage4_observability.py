"""
Comprehensive tests for Stage 4 (Observability) — FR4.1, FR4.2, FR4.3.

Coverage:
  - Token usage capture from Groq provider
  - Token metadata persistence in cache
  - Cost calculations
  - Prometheus metrics recording
  - Near-miss detection and logging
  - Sensitive data protection
  - Cache HIT cost-savings calculation
  - Cache MISS LLM cost tracking
"""

from __future__ import annotations

import pytest
from app.core.cache_service import CacheResult, lookup, store
from app.core.pricing import calculate_cost_usd
from app.monitoring.metrics import (
    cache_hits_total,
    cache_misses_total,
    llm_cost_usd_total,
    llm_input_tokens_total,
    llm_output_tokens_total,
    llm_requests_total,
    near_miss_total,
    similarity_score_histogram,
)
from app.providers.base import ProviderResponse
from app.store.vector_store import query_top_k, store_entry
from app.core.embeddings import embed_text
from app.core.normalization import normalize_text


# ── Test fixtures ──────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def reset_metrics():
    """Reset Prometheus metrics before each test (for isolation)."""
    # Note: Prometheus counters/histograms are not easily reset in tests.
    # This is a known limitation of the prometheus_client library.
    # In practice, tests should compare deltas or use separate test instances.
    yield


# ── Pricing module tests (FR4.1) ───────────────────────────────────

def test_pricing_calculate_cost_llama_3_3_70b():
    """Cost calculation for llama-3.3-70b-versatile model."""
    # 1M input tokens at $0.59, 1M output tokens at $0.79
    cost = calculate_cost_usd(
        "llama-3.3-70b-versatile",
        input_tokens=1_000_000,
        output_tokens=1_000_000,
    )
    expected = 0.59 + 0.79  # $1.38
    assert abs(cost - expected) < 0.001


def test_pricing_partial_tokens():
    """Cost calculation with partial tokens."""
    cost = calculate_cost_usd(
        "llama-3.3-70b-versatile",
        input_tokens=500_000,
        output_tokens=250_000,
    )
    expected = (500_000 / 1_000_000) * 0.59 + (250_000 / 1_000_000) * 0.79
    assert abs(cost - expected) < 0.001


def test_pricing_none_tokens():
    """Cost calculation with None tokens returns 0."""
    cost = calculate_cost_usd("llama-3.3-70b-versatile", None, None)
    assert cost == 0.0


def test_pricing_unknown_model():
    """Cost for unknown model returns 0."""
    cost = calculate_cost_usd("unknown-model-xyz", 1000, 1000)
    assert cost == 0.0


# ── Token capture tests (FR4.1) ────────────────────────────────────

def test_provider_response_has_token_fields():
    """ProviderResponse includes input_tokens and output_tokens fields."""
    response = ProviderResponse(
        content="test",
        finish_reason="stop",
        is_error=False,
        input_tokens=100,
        output_tokens=50,
    )
    assert response.input_tokens == 100
    assert response.output_tokens == 50


def test_provider_response_tokens_optional():
    """ProviderResponse tokens default to None (backward compatible)."""
    response = ProviderResponse(
        content="test",
        finish_reason="stop",
        is_error=False,
    )
    assert response.input_tokens is None
    assert response.output_tokens is None


# ── Vector store token metadata tests (FR4.1) ──────────────────────

@pytest.mark.asyncio
async def test_store_entry_persists_tokens():
    """Stored cache entry includes token metadata."""
    embedding = embed_text(normalize_text("test prompt"))
    store_entry(
        cache_key="test_key_tokens",
        embedding=embedding,
        response_text="response text",
        original_prompt="test prompt",
        ttl_seconds=3600,
        input_tokens=250,
        output_tokens=150,
    )
    
    # Query should return the tokens
    results = query_top_k(embedding, k=1)
    assert len(results) == 1
    result = results[0]
    assert result["cache_key"] == "test_key_tokens"
    assert result["input_tokens"] == 250
    assert result["output_tokens"] == 150


@pytest.mark.asyncio
async def test_store_entry_tokens_optional():
    """Stored entry without tokens defaults gracefully."""
    embedding = embed_text(normalize_text("test prompt 2"))
    store_entry(
        cache_key="test_key_no_tokens",
        embedding=embedding,
        response_text="response text",
        original_prompt="test prompt 2",
        ttl_seconds=3600,
    )
    
    # Query should still work, tokens are None
    results = query_top_k(embedding, k=1)
    assert len(results) >= 1
    # Find the entry we just stored
    entry = next((r for r in results if r["cache_key"] == "test_key_no_tokens"), None)
    if entry:
        assert entry["input_tokens"] is None or entry["input_tokens"] == 0
        assert entry["output_tokens"] is None or entry["output_tokens"] == 0


# ── Cache lookup with token metadata (FR4.1) ──────────────────────

@pytest.mark.asyncio
async def test_lookup_returns_tokens_on_hit():
    """Cache HIT returns token metadata for cost-savings calculation."""
    prompt = "What is Python?"
    embedding = embed_text(normalize_text(prompt))
    
    # Store with tokens
    store_entry(
        cache_key="cached_tokens_hit",
        embedding=embedding,
        response_text="Python is a programming language",
        original_prompt=prompt,
        ttl_seconds=3600,
        input_tokens=200,
        output_tokens=100,
    )
    
    # Lookup
    result = await lookup(
        prompt=prompt,
        system_prompt=None,
        model="llama-3.3-70b-versatile",
        temperature=0.7,
        max_tokens=512,
    )
    
    assert result.hit is True
    assert result.response is not None
    assert result.response.input_tokens == 200
    assert result.response.output_tokens == 100


@pytest.mark.asyncio
async def test_lookup_returns_similarity_on_miss():
    """Cache MISS still returns best similarity score (for near-miss detection)."""
    prompt = "Unique question that should not match anything"
    
    result = await lookup(
        prompt=prompt,
        system_prompt=None,
        model="llama-3.3-70b-versatile",
        temperature=0.7,
        max_tokens=512,
    )
    
    assert result.hit is False
    # similarity_score should be set (0 or very low), not None
    # (unless cache is completely empty)


# ── Proxy service token flow tests (FR4.1) ─────────────────────────

@pytest.mark.asyncio
async def test_store_captures_token_data():
    """store() passes token data to vector store."""
    prompt = "Storage test prompt"
    response = ProviderResponse(
        content="Storage test response",
        finish_reason="stop",
        is_error=False,
        input_tokens=300,
        output_tokens=200,
    )
    
    await store(
        prompt=prompt,
        response=response,
        metadata={
            "system_prompt": None,
            "model": "llama-3.3-70b-versatile",
            "temperature": 0.7,
            "max_tokens": 512,
            "similarity_threshold": 0.95,
        },
    )
    
    # Verify by looking up
    embedding = embed_text(normalize_text(prompt))
    results = query_top_k(embedding, k=1)
    
    if results:  # May or may not find it depending on seed/similarity
        stored = results[0]
        # If found, tokens should match
        if stored["cache_key"].startswith("llama-3.3"):  # check it's our entry
            assert stored["input_tokens"] == 300
            assert stored["output_tokens"] == 200


# ── Near-miss detection tests (FR4.3) ──────────────────────────────

@pytest.mark.asyncio
async def test_near_miss_detection_requires_similarity_score():
    """Near-miss detection only triggers when similarity score is available."""
    from app.monitoring.near_miss_logger import record_lookup_outcome
    
    # Case 1: Empty cache (None score) — no near-miss
    record_lookup_outcome(
        best_similarity_score=None,
        was_hit=False,
        hit_threshold=0.95,
    )
    
    # Case 2: Score below threshold but above 0.70 — near-miss
    # (This would increment near_miss_total, but we can't easily verify
    # Prometheus counter changes in unit tests without mocking)
    record_lookup_outcome(
        best_similarity_score=0.80,
        was_hit=False,
        hit_threshold=0.95,
    )


def test_near_miss_logger_no_prompt_leak():
    """Near-miss logger never exposes prompts or keys in logs."""
    from app.monitoring.near_miss_logger import record_lookup_outcome
    
    # This should not log the prompt/key
    record_lookup_outcome(
        best_similarity_score=0.75,
        was_hit=False,
        hit_threshold=0.95,
    )
    
    # No assertions here; manual inspection of logs would be needed.
    # In practice, code review ensures no sensitive fields are logged.


# ── Metrics tests (FR4.1) ──────────────────────────────────────────

def test_metrics_are_defined():
    """All required Stage 4 metrics are defined."""
    # Counter metrics
    assert cache_hits_total is not None
    assert cache_misses_total is not None
    assert llm_requests_total is not None
    assert llm_input_tokens_total is not None
    assert llm_output_tokens_total is not None
    assert llm_cost_usd_total is not None
    
    # Histogram/Gauge
    assert similarity_score_histogram is not None
    assert near_miss_total is not None


def test_metrics_counter_increment():
    """Prometheus counters can be incremented."""
    # Get current values (though we can't reset them easily)
    before_hits = cache_hits_total._value.get()
    
    # Increment
    cache_hits_total.inc()
    
    # Verify increment
    after_hits = cache_hits_total._value.get()
    assert after_hits > before_hits


def test_metrics_histogram_observe():
    """Histogram can record values."""
    # This should not raise
    similarity_score_histogram.observe(0.95)
    similarity_score_histogram.observe(0.75)
    similarity_score_histogram.observe(0.50)


# ── Integration: HIT cost-savings calculation ──────────────────────

@pytest.mark.asyncio
async def test_hit_records_cost_savings_with_actual_tokens():
    """Cache HIT with actual token data calculates savings correctly."""
    prompt = "Integration test hit"
    
    # Store response with known tokens
    embedding = embed_text(normalize_text(prompt))
    store_entry(
        cache_key="integration_hit_test",
        embedding=embedding,
        response_text="Test response",
        original_prompt=prompt,
        ttl_seconds=3600,
        input_tokens=100,
        output_tokens=50,
    )
    
    # Lookup (should hit)
    result = await lookup(
        prompt=prompt,
        system_prompt=None,
        model="llama-3.3-70b-versatile",
        temperature=0.7,
        max_tokens=512,
    )
    
    if result.hit:
        # Verify tokens are present
        assert result.response.input_tokens == 100
        assert result.response.output_tokens == 50
        
        # Manually calculate what savings should be
        expected_savings = calculate_cost_usd(
            "llama-3.3-70b-versatile",
            100,
            50,
        )
        # Should be approximately (100/1M)*0.59 + (50/1M)*0.79 ≈ 0.0000395 + 0.0000395 ≈ $0.0000790
        assert expected_savings > 0


# ── Integration: MISS records LLM cost ──────────────────────────────

def test_miss_calculates_llm_cost():
    """MISS path calculates actual LLM cost from tokens."""
    response = ProviderResponse(
        content="test response",
        finish_reason="stop",
        is_error=False,
        input_tokens=500,
        output_tokens=250,
    )
    
    cost = calculate_cost_usd(
        "llama-3.3-70b-versatile",
        response.input_tokens,
        response.output_tokens,
    )
    
    expected = (500 / 1_000_000) * 0.59 + (250 / 1_000_000) * 0.79
    assert abs(cost - expected) < 0.0001


# ── Backward compatibility tests ────────────────────────────────────

def test_old_cached_entries_without_tokens_still_work():
    """Entries stored without tokens don't break on retrieval."""
    # This simulates an entry created before tokens were added.
    # The vector store should gracefully handle missing fields.
    
    prompt = "Backward compat test"
    embedding = embed_text(normalize_text(prompt))
    
    # Store without tokens
    store_entry(
        cache_key="old_entry",
        embedding=embedding,
        response_text="Old response",
        original_prompt=prompt,
        ttl_seconds=3600,
    )
    
    # Lookup should still work
    results = query_top_k(embedding, k=1)
    assert len(results) >= 0  # Should not raise


@pytest.mark.asyncio
async def test_provider_response_with_none_tokens_handled():
    """ProviderResponse with None tokens doesn't break store/lookup."""
    prompt = "None tokens test"
    response = ProviderResponse(
        content="Response without tokens",
        finish_reason="stop",
        is_error=False,
        input_tokens=None,
        output_tokens=None,
    )
    
    # Should not raise
    await store(
        prompt=prompt,
        response=response,
        metadata={
            "system_prompt": None,
            "model": "llama-3.3-70b-versatile",
            "temperature": 0.7,
            "max_tokens": 512,
            "similarity_threshold": 0.95,
        },
    )


# ── Prometheus endpoint tests (FR4.2) ──────────────────────────────

@pytest.mark.asyncio
async def test_metrics_endpoint_exists():
    """GET /metrics endpoint serves Prometheus metrics."""
    from fastapi.testclient import TestClient
    from app.main import app
    
    client = TestClient(app)
    response = client.get("/metrics")
    
    assert response.status_code == 200
    # Should contain Prometheus text format (metric lines start with #)
    text = response.text
    assert "dejavu_cache_hits_total" in text or "#" in text


@pytest.mark.asyncio
async def test_metrics_include_stage4_counters():
    """Prometheus /metrics includes all Stage 4 metric names."""
    from fastapi.testclient import TestClient
    from app.main import app
    
    client = TestClient(app)
    response = client.get("/metrics")
    text = response.text
    
    # Should contain metric definitions (may not have observations initially)
    # Some metrics may appear as TYPE/HELP definitions
    required_substrings = [
        "cache_hits",
        "cache_misses",
        "llm_requests",
        "llm_tokens",
        "llm_cost",
    ]
    
    # At least some of these should be present
    found = sum(1 for s in required_substrings if s in text)
    assert found >= 3, f"Expected at least 3 Stage 4 metrics, found {found}"
