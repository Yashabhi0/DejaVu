"""
Prometheus metric definitions for the Déjà Vu semantic cache proxy (FR4.1).

Single responsibility: declare all process-lifetime Prometheus metrics at
module scope so they are registered once and shared across all imports.
No computation or business logic lives here — callers increment/observe
these objects directly.
"""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

# ── Cache outcome counters ──────────────────────────────────────────────

cache_hits_total = Counter(
    "dejavu_cache_hits_total",
    "Total number of requests served from the semantic cache (hit path).",
)

cache_misses_total = Counter(
    "dejavu_cache_misses_total",
    "Total number of requests that bypassed the cache and hit the provider (miss path).",
)

# ── Request latency ─────────────────────────────────────────────────────

request_latency_seconds = Histogram(
    "dejavu_request_latency_seconds",
    "End-to-end request latency in seconds, labelled by cache outcome.",
    labelnames=["outcome"],          # outcome: "hit" | "miss"
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0),
)

# ── Cost savings ────────────────────────────────────────────────────────

estimated_cost_savings_total = Counter(
    "dejavu_estimated_cost_savings_usd_total",
    "Cumulative estimated USD saved by serving responses from cache instead of the provider.",
)

# ── LLM token usage (FR4.1) ─────────────────────────────────────────────

llm_input_tokens_total = Counter(
    "dejavu_llm_input_tokens_total",
    "Total input tokens sent to the LLM provider (cache misses only).",
)

llm_output_tokens_total = Counter(
    "dejavu_llm_output_tokens_total",
    "Total output tokens received from the LLM provider (cache misses only).",
)

llm_requests_total = Counter(
    "dejavu_llm_requests_total",
    "Total requests forwarded to the LLM provider (cache misses, including errors).",
)

# ── Cost tracking (FR4.1) ───────────────────────────────────────────────

llm_cost_usd_total = Counter(
    "dejavu_llm_cost_usd_total",
    "Cumulative USD cost of all requests to the LLM provider (cache misses only).",
)

# ── Cache size ──────────────────────────────────────────────────────────

cache_size_gauge = Gauge(
    "dejavu_cache_size_entries",
    "Current number of entries stored in the semantic cache index.",
)

# ── Near-miss observability (FR4.3) ─────────────────────────────────────

near_miss_total = Counter(
    "dejavu_near_miss_total",
    "Total number of requests whose best similarity score fell below the hit threshold (near-misses).",
)

similarity_score_histogram = Histogram(
    "dejavu_similarity_score",
    "Distribution of best cosine-similarity scores observed during cache lookup.",
    buckets=(0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9, 0.92, 0.94, 0.95, 0.96, 0.98, 1.0),
)
