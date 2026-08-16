"""Monitoring package — Prometheus metrics and near-miss logging."""

from app.monitoring.metrics import (
    cache_hits_total,
    cache_misses_total,
    cache_size_gauge,
    estimated_cost_savings_total,
    llm_cost_usd_total,
    llm_input_tokens_total,
    llm_output_tokens_total,
    llm_requests_total,
    near_miss_total,
    request_latency_seconds,
    similarity_score_histogram,
)

__all__ = [
    "cache_hits_total",
    "cache_misses_total",
    "cache_size_gauge",
    "estimated_cost_savings_total",
    "llm_cost_usd_total",
    "llm_input_tokens_total",
    "llm_output_tokens_total",
    "llm_requests_total",
    "near_miss_total",
    "request_latency_seconds",
    "similarity_score_histogram",
]
