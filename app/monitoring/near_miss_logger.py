"""
Near-miss query logger for threshold tuning (FR4.3).

Single responsibility: read near-miss counts and similarity scores from
Person A's cache layer and push them into the dejavu_near_miss_total
counter and dejavu_similarity_score histogram defined in metrics.py.

A "near miss" is a lookup whose best cosine-similarity score fell below
the configured hit threshold but above some meaningful lower bound —
i.e. the cache almost served a response but didn't. Tracking these
events lets operators tune the similarity threshold via the Grafana
threshold-vs-hit-rate panel.

This module is intentionally passive: it exposes one public function,
record_lookup_outcome(), that proxy_service (or the cache layer itself)
calls after every lookup with the raw similarity score and whether it
was a hit or miss. No polling, no background threads.
"""

from __future__ import annotations

import logging

from app.monitoring.metrics import near_miss_total, similarity_score_histogram

logger = logging.getLogger(__name__)

# ── Near-miss boundary ──────────────────────────────────────────────────
# Lookups with a best score in [NEAR_MISS_LOW, threshold) are counted as
# near misses. Scores below NEAR_MISS_LOW are considered unrelated queries
# and are excluded from the near-miss counter (but still go into the
# similarity histogram).
_NEAR_MISS_LOW: float = 0.70


def record_lookup_outcome(
    best_similarity_score: float | None,
    was_hit: bool,
    threshold: float | None = None,
    hit_threshold: float | None = None,
    near_miss_threshold: float | None = None,
) -> None:
    """Push a single lookup outcome into Prometheus metrics.

    Call this once per non-streaming request, after cache_service.lookup()
    returns, with the best similarity score it found and whether the lookup
    produced a hit.

    Args:
        best_similarity_score: Highest cosine similarity found among
            candidate cache entries, or None if the index was empty.
        was_hit: True if the lookup result exceeded the hit threshold.
        threshold: Alias for hit_threshold (for backward compatibility).
        hit_threshold: The cache hit threshold that was applied (from
            settings.similarity_threshold_default).
        near_miss_threshold: The near-miss lower-bound threshold (defaults
            to settings.near_miss_threshold or 0.70).
    """
    if best_similarity_score is None:
        # Empty index — nothing to record.
        return

    eff_hit_threshold = hit_threshold if hit_threshold is not None else (
        threshold if threshold is not None else 0.95
    )
    eff_near_miss_threshold = near_miss_threshold if near_miss_threshold is not None else _NEAR_MISS_LOW

    # Always push the raw score into the distribution histogram.
    similarity_score_histogram.observe(best_similarity_score)

    # Count as near-miss only when it was a miss but close to the hit threshold.
    # near_miss_threshold <= similarity < cache_hit_threshold -> NEAR_MISS
    if not was_hit and eff_near_miss_threshold <= best_similarity_score < eff_hit_threshold:
        near_miss_total.inc()
        logger.info(
            "Near-miss recorded: similarity=%.4f hit_threshold=%.4f near_miss_threshold=%.4f",
            best_similarity_score,
            eff_hit_threshold,
            eff_near_miss_threshold,
        )


# ── Cache-layer integration point ──────────────────────────────────────
# TODO (confirm with Person A): the functions below assume the following
# accessor exists on app.core.cache_service:
#
#   async def get_near_miss_stats() -> NearMissStats:
#       ...
#
#   @dataclass
#   class NearMissStats:
#       recent_near_miss_count: int       # near misses since last reset
#       avg_best_similarity: float | None # mean best score over recent window
#
# Once confirmed, replace the stub below with the real import and remove
# this TODO comment.  Until then, push_near_miss_stats() is a no-op.

try:
    from app.core.cache_service import get_near_miss_stats as _get_near_miss_stats  # type: ignore[import]

    _STATS_AVAILABLE = True
except ImportError:
    _get_near_miss_stats = None  # type: ignore[assignment]
    _STATS_AVAILABLE = False


async def push_near_miss_stats() -> None:
    """Fetch aggregate near-miss stats from the cache layer and push to Prometheus.

    Intended to be called periodically (e.g. on a background task or after
    each request batch) rather than per-request. No-op until Person A
    delivers get_near_miss_stats().
    """
    if not _STATS_AVAILABLE or _get_near_miss_stats is None:
        return

    stats = await _get_near_miss_stats()

    if stats.avg_best_similarity is not None:
        similarity_score_histogram.observe(stats.avg_best_similarity)

    if stats.recent_near_miss_count > 0:
        near_miss_total.inc(stats.recent_near_miss_count)
        logger.info(
            "Pushed %d near-miss(es) from cache layer stats.",
            stats.recent_near_miss_count,
        )
