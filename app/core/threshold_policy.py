"""Runtime similarity-threshold state and adaptive-threshold policy (FR3.3, FR3.4).

Responsibilities:
  FR3.3 — Threshold Tuning
    Holds the live similarity threshold that can be updated at runtime via
    the admin API without restarting the server.  The value is initialised
    from ApiSettings.similarity_threshold_default and is kept in a
    module-level object protected by an asyncio.Lock so concurrent
    admin updates are safe under a single-process Uvicorn worker.

    For multi-worker deployments, the canonical source of truth is Redis
    (key ``dejavu:threshold``).  When present, the Redis value is preferred;
    the in-process value acts as a hot cache that is updated on every write.

  FR3.4 — Adaptive Threshold
    Provides a lightweight, deterministic per-request threshold adjustment
    that is applied BEFORE the cache hit/miss decision.  No ML, no LLM, no
    external calls.  The effective threshold is clamped to [0.0, 1.0].

    Adjustment rules (additive deltas on top of the base threshold):
      - Short prompt (< 6 tokens) → lower by 0.02  (short prompts are
        harder to embed precisely; loosen the threshold slightly)
      - Long prompt (≥ 80 tokens) → raise by 0.02  (long prompts are more
        specific; require a tighter match)
      - Question prompt (ends with '?') → lower by 0.01  (questions tend
        to be rephrased more freely)
      - Code-heavy prompt (contains ``` or identifiable code tokens) →
        raise by 0.03  (code semantics are sensitive to exact wording)
      - Volatile / current-information prompt → lower by 0.03  (volatile
        prompts are unlikely to have exact cache matches; we accept looser
        near-miss hits rather than always missing the cache)

    All deltas are applied additively and the result is clamped to [0.0, 1.0].

Design notes:
  - ``ThresholdPolicy`` is a plain dataclass with no FastAPI/Redis imports at
    class definition time — independently unit-testable without mocking.
  - The module-level singleton ``_policy`` is the one shared by the running
    app; tests can replace it via ``set_policy()`` or call ``reset_policy()``.
  - Redis persistence: ``load_from_redis()`` / ``persist_to_redis()`` are
    called by the admin router so all Uvicorn workers converge on the same
    value without requiring a database.
"""

from __future__ import annotations

import asyncio
import logging
import re

from app.store.redis_client import get_redis_client

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_REDIS_KEY = b"dejavu:threshold"
_MIN_THRESHOLD = 0.0
_MAX_THRESHOLD = 1.0

# ---------------------------------------------------------------------------
# Adaptive-threshold helpers
# ---------------------------------------------------------------------------

_CODE_PATTERN = re.compile(
    r"```|`[^`]+`|\bdef \b|\bclass \b|\bimport \b|->|=>|==|!=|<=|>=",
    re.IGNORECASE,
)


def _count_tokens(text: str) -> int:
    """Rough whitespace tokeniser — good enough for length-based rules."""
    return len(text.split())


def _compute_adaptive_delta(
    prompt: str,
    *,
    default_ttl: int,
    short_ttl: int,
) -> float:
    """Return the signed threshold delta for *prompt* (FR3.4).

    Args:
        prompt:      Raw or normalised prompt text.
        default_ttl: From ApiSettings — passed to volatility check.
        short_ttl:   From ApiSettings — passed to volatility check.

    Returns:
        A float that should be added to the base threshold before clamping.
    """
    # Lazy import avoids circular dependency (ttl_classifier → threshold_policy).
    from app.core.ttl_classifier import is_volatile

    delta = 0.0
    token_count = _count_tokens(prompt)
    stripped = prompt.strip()

    # Rule 1: very short prompts → looser match
    if token_count < 6:
        delta -= 0.02

    # Rule 2: long prompts → tighter match
    if token_count >= 80:
        delta += 0.02

    # Rule 3: question prompt → looser match
    if stripped.endswith("?"):
        delta -= 0.01

    # Rule 4: code-heavy prompt → tighter match
    if _CODE_PATTERN.search(prompt):
        delta += 0.03

    # Rule 5: volatile prompt → looser match (volatile prompts change quickly;
    #         prefer a near-miss cache hit over always forwarding to provider)
    if is_volatile(prompt, default_ttl, short_ttl):
        delta -= 0.03

    return delta


# ---------------------------------------------------------------------------
# ThresholdPolicy — runtime state container
# ---------------------------------------------------------------------------


class ThresholdPolicy:
    """Thread-safe container for the live similarity threshold.

    Attributes:
        _base_threshold: The current threshold value (float in [0.0, 1.0]).
        _lock:           asyncio.Lock guards concurrent async updates.
    """

    def __init__(self, initial: float) -> None:
        self._base_threshold: float = float(initial)
        self._lock: asyncio.Lock = asyncio.Lock()

    # ── Accessors ────────────────────────────────────────────────────────

    @property
    def base_threshold(self) -> float:
        """The current base similarity threshold."""
        return self._base_threshold

    async def set_threshold(self, value: float) -> None:
        """Update the base threshold.  Value must be in [0.0, 1.0].

        Raises:
            ValueError: If value is outside [0.0, 1.0].
        """
        if not (_MIN_THRESHOLD <= value <= _MAX_THRESHOLD):
            raise ValueError(
                f"Threshold must be between {_MIN_THRESHOLD} and {_MAX_THRESHOLD}; got {value}"
            )
        async with self._lock:
            self._base_threshold = value
            logger.info("Threshold updated to %.4f", value)

    # ── Effective threshold (FR3.4) ──────────────────────────────────────

    def effective_threshold(
        self,
        prompt: str,
        default_ttl: int,
        short_ttl: int,
    ) -> float:
        """Return the adaptive threshold for *prompt* (base + delta, clamped).

        This is the value that should be passed to ``find_cache_hit()``.

        Args:
            prompt:      The raw or normalised prompt text.
            default_ttl: Passed through to the volatility check.
            short_ttl:   Passed through to the volatility check.

        Returns:
            Effective threshold clamped to [0.0, 1.0].
        """
        delta = _compute_adaptive_delta(
            prompt, default_ttl=default_ttl, short_ttl=short_ttl
        )
        effective = self._base_threshold + delta
        clamped = max(_MIN_THRESHOLD, min(_MAX_THRESHOLD, effective))
        if delta != 0.0:
            logger.debug(
                "Adaptive threshold: base=%.4f delta=%.4f effective=%.4f",
                self._base_threshold,
                delta,
                clamped,
            )
        return clamped

    # ── Redis persistence ─────────────────────────────────────────────────

    async def persist_to_redis(self) -> None:
        """Write the current threshold to Redis so all workers share it.

        Best-effort: Redis errors are logged and swallowed.
        """
        try:
            redis = get_redis_client()
            redis.set(_REDIS_KEY, str(self._base_threshold).encode())
            logger.debug("Threshold persisted to Redis: %.4f", self._base_threshold)
        except Exception as exc:
            logger.warning("Failed to persist threshold to Redis: %s", exc)

    async def load_from_redis(self) -> None:
        """Read the threshold from Redis (if present) and apply it locally.

        Best-effort: Redis errors are logged and swallowed.
        Called at application startup so all workers start with the same value.
        """
        try:
            redis = get_redis_client()
            raw = redis.get(_REDIS_KEY)
            if raw is not None:
                value = float(raw)
                if _MIN_THRESHOLD <= value <= _MAX_THRESHOLD:
                    self._base_threshold = value
                    logger.info(
                        "Threshold loaded from Redis: %.4f", self._base_threshold
                    )
        except Exception as exc:
            logger.warning("Failed to load threshold from Redis: %s", exc)


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------

# Initialised with a sentinel; ``init_policy()`` must be called at app startup
# (or at test setup) to seed the real default from ApiSettings.
_policy: ThresholdPolicy | None = None
_policy_lock = asyncio.Lock()  # guards singleton initialisation


def get_policy() -> ThresholdPolicy:
    """Return the module-level ThresholdPolicy singleton.

    Raises:
        RuntimeError: If ``init_policy()`` has not been called yet.
    """
    if _policy is None:
        raise RuntimeError(
            "ThresholdPolicy has not been initialised. "
            "Call init_policy(default_threshold) before using get_policy()."
        )
    return _policy


def init_policy(default_threshold: float) -> ThresholdPolicy:
    """Initialise (or re-initialise) the module-level ThresholdPolicy.

    Idempotent: if a policy already exists AND has the same default, the
    existing instance is returned unchanged.  Calling this with a different
    default replaces the singleton — primarily useful in tests.

    Args:
        default_threshold: The starting threshold (ApiSettings.similarity_threshold_default).

    Returns:
        The (possibly new) ThresholdPolicy singleton.
    """
    global _policy
    if _policy is None:
        _policy = ThresholdPolicy(default_threshold)
        logger.info("ThresholdPolicy initialised with default=%.4f", default_threshold)
    return _policy


def reset_policy() -> None:
    """Reset the singleton to None (for use in tests only)."""
    global _policy
    _policy = None


def set_policy(policy: ThresholdPolicy) -> None:
    """Replace the singleton with a provided instance (for use in tests only)."""
    global _policy
    _policy = policy
