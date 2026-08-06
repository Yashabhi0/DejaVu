"""Monitoring package — Prometheus metrics and near-miss logging."""

from app.monitoring.metrics import (
    cache_hits_total,
    cache_misses_total,
    cache_size_gauge,
    estimated_cost_savings_total,
    near_miss_total,
    request_latency_seconds,
    similarity_score_histogram,
)

__all__ = [
    "cache_hits_total",
    "cache_misses_total",
    "cache_size_gauge",
    "estimated_cost_savings_total",
    "near_miss_total",
    "request_latency_seconds",
    "similarity_score_histogram",
]
