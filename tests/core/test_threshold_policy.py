"""Tests for threshold_policy.py — FR3.3 (threshold tuning) + FR3.4 (adaptive thresholds).

All tests are pure unit tests: no Redis, no embeddings, no network calls.
Redis persistence methods are tested with a mock.
"""

from __future__ import annotations

import pytest
import asyncio

from app.core.threshold_policy import (
    ThresholdPolicy,
    _compute_adaptive_delta,
    get_policy,
    init_policy,
    reset_policy,
    set_policy,
)

# ---------------------------------------------------------------------------
# TTL constants (mirror ApiSettings defaults)
# ---------------------------------------------------------------------------

_DEFAULT_TTL = 86400
_SHORT_TTL = 3600


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def fresh_policy():
    """Reset the module-level singleton before every test."""
    reset_policy()
    yield
    reset_policy()


# ===========================================================================
# FR3.3 — ThresholdPolicy basic state
# ===========================================================================


def test_init_policy_stores_default() -> None:
    policy = init_policy(0.95)
    assert policy.base_threshold == 0.95


def test_init_policy_returns_same_singleton_on_second_call() -> None:
    p1 = init_policy(0.95)
    p2 = init_policy(0.95)
    assert p1 is p2


def test_get_policy_raises_before_init() -> None:
    with pytest.raises(RuntimeError, match="not been initialised"):
        get_policy()


def test_get_policy_returns_instance_after_init() -> None:
    init_policy(0.90)
    policy = get_policy()
    assert policy.base_threshold == 0.90


@pytest.mark.asyncio
async def test_set_threshold_updates_base() -> None:
    policy = init_policy(0.95)
    await policy.set_threshold(0.80)
    assert policy.base_threshold == 0.80


@pytest.mark.asyncio
async def test_set_threshold_boundary_zero() -> None:
    policy = init_policy(0.95)
    await policy.set_threshold(0.0)
    assert policy.base_threshold == 0.0


@pytest.mark.asyncio
async def test_set_threshold_boundary_one() -> None:
    policy = init_policy(0.95)
    await policy.set_threshold(1.0)
    assert policy.base_threshold == 1.0


@pytest.mark.asyncio
async def test_set_threshold_rejects_above_one() -> None:
    policy = init_policy(0.95)
    with pytest.raises(ValueError):
        await policy.set_threshold(1.01)


@pytest.mark.asyncio
async def test_set_threshold_rejects_below_zero() -> None:
    policy = init_policy(0.95)
    with pytest.raises(ValueError):
        await policy.set_threshold(-0.01)


@pytest.mark.asyncio
async def test_set_threshold_concurrent_updates_are_safe() -> None:
    """Concurrent set_threshold() calls converge without race conditions."""
    policy = init_policy(0.95)

    async def updater(val: float) -> None:
        await policy.set_threshold(val)

    await asyncio.gather(
        updater(0.80),
        updater(0.85),
        updater(0.90),
    )
    # Exactly one of the values must have won; no corruption.
    assert policy.base_threshold in {0.80, 0.85, 0.90}


def test_reset_policy_clears_singleton() -> None:
    init_policy(0.95)
    reset_policy()
    with pytest.raises(RuntimeError):
        get_policy()


def test_set_policy_replaces_singleton() -> None:
    custom = ThresholdPolicy(0.70)
    set_policy(custom)
    assert get_policy() is custom


# ===========================================================================
# FR3.3 — threshold persists to Redis (mocked)
# ===========================================================================


@pytest.mark.asyncio
async def test_persist_to_redis_calls_set(monkeypatch) -> None:
    """persist_to_redis() calls redis.set() with the encoded threshold."""
    from unittest.mock import MagicMock, patch

    mock_redis = MagicMock()
    mock_redis.set = MagicMock()

    with patch("app.core.threshold_policy.get_redis_client", return_value=mock_redis):
        policy = ThresholdPolicy(0.88)
        await policy.persist_to_redis()

    mock_redis.set.assert_called_once_with(b"dejavu:threshold", b"0.88")


@pytest.mark.asyncio
async def test_persist_to_redis_swallows_exceptions(monkeypatch) -> None:
    """persist_to_redis() does not raise when Redis is unavailable."""
    from unittest.mock import patch

    with patch(
        "app.core.threshold_policy.get_redis_client",
        side_effect=Exception("Redis down"),
    ):
        policy = ThresholdPolicy(0.88)
        await policy.persist_to_redis()  # must not raise


@pytest.mark.asyncio
async def test_load_from_redis_updates_threshold(monkeypatch) -> None:
    """load_from_redis() updates base_threshold when a valid value is stored."""
    from unittest.mock import MagicMock, patch

    mock_redis = MagicMock()
    mock_redis.get = MagicMock(return_value=b"0.75")

    with patch("app.core.threshold_policy.get_redis_client", return_value=mock_redis):
        policy = ThresholdPolicy(0.95)
        await policy.load_from_redis()

    assert policy.base_threshold == pytest.approx(0.75)


@pytest.mark.asyncio
async def test_load_from_redis_ignores_missing_key(monkeypatch) -> None:
    """load_from_redis() leaves threshold unchanged when key is absent."""
    from unittest.mock import MagicMock, patch

    mock_redis = MagicMock()
    mock_redis.get = MagicMock(return_value=None)

    with patch("app.core.threshold_policy.get_redis_client", return_value=mock_redis):
        policy = ThresholdPolicy(0.95)
        await policy.load_from_redis()

    assert policy.base_threshold == pytest.approx(0.95)


@pytest.mark.asyncio
async def test_load_from_redis_swallows_exceptions() -> None:
    from unittest.mock import patch

    with patch(
        "app.core.threshold_policy.get_redis_client",
        side_effect=Exception("Redis down"),
    ):
        policy = ThresholdPolicy(0.95)
        await policy.load_from_redis()  # must not raise
    assert policy.base_threshold == pytest.approx(0.95)


# ===========================================================================
# FR3.4 — _compute_adaptive_delta() rules
# ===========================================================================


def test_adaptive_delta_zero_for_normal_prompt() -> None:
    """A plain medium-length question that is not volatile should have delta=0."""
    prompt = "Explain how quicksort works in detail with a step by step walkthrough."
    delta = _compute_adaptive_delta(
        prompt, default_ttl=_DEFAULT_TTL, short_ttl=_SHORT_TTL
    )
    # This prompt: ~12 tokens (not short, not long), no '?', no code, not volatile
    assert delta == pytest.approx(0.0)


def test_adaptive_delta_lower_for_short_prompt() -> None:
    """Prompts with < 6 tokens get a negative delta (loosen the threshold)."""
    prompt = "Hi"
    delta = _compute_adaptive_delta(
        prompt, default_ttl=_DEFAULT_TTL, short_ttl=_SHORT_TTL
    )
    assert delta < 0


def test_adaptive_delta_raise_for_long_prompt() -> None:
    """Prompts with >= 80 tokens get a positive delta (tighten the threshold)."""
    prompt = " ".join(["word"] * 85)
    delta = _compute_adaptive_delta(
        prompt, default_ttl=_DEFAULT_TTL, short_ttl=_SHORT_TTL
    )
    assert delta > 0


def test_adaptive_delta_lower_for_question() -> None:
    """Prompts ending with '?' receive a small negative delta."""
    prompt = "What is the meaning of life and the universe and everything else?"
    delta = _compute_adaptive_delta(
        prompt, default_ttl=_DEFAULT_TTL, short_ttl=_SHORT_TTL
    )
    assert delta < 0


def test_adaptive_delta_raise_for_code_prompt() -> None:
    """Prompts containing code signals get a positive delta."""
    prompt = "What does this function do?\n```python\ndef foo(x):\n    return x * 2\n```"
    delta = _compute_adaptive_delta(
        prompt, default_ttl=_DEFAULT_TTL, short_ttl=_SHORT_TTL
    )
    # code block (+0.03) + question (-0.01) = net +0.02 > 0
    assert delta > 0


def test_adaptive_delta_lower_for_volatile_prompt() -> None:
    """Volatile prompts (temporal/real-time) get a negative delta."""
    prompt = "What is the current Bitcoin price?"
    delta = _compute_adaptive_delta(
        prompt, default_ttl=_DEFAULT_TTL, short_ttl=_SHORT_TTL
    )
    assert delta < 0


# ===========================================================================
# FR3.4 — effective_threshold() integration
# ===========================================================================


def test_effective_threshold_clamped_to_zero() -> None:
    """Effective threshold never goes below 0.0."""
    policy = ThresholdPolicy(0.01)  # base very low
    # A short volatile question should push delta well negative but still clamp
    effective = policy.effective_threshold(
        "hi?", default_ttl=_DEFAULT_TTL, short_ttl=_SHORT_TTL
    )
    assert effective >= 0.0


def test_effective_threshold_clamped_to_one() -> None:
    """Effective threshold never exceeds 1.0."""
    policy = ThresholdPolicy(0.99)  # base near ceiling
    long_code_prompt = "```python\n" + " ".join(["x"] * 90) + "\n```"
    effective = policy.effective_threshold(
        long_code_prompt, default_ttl=_DEFAULT_TTL, short_ttl=_SHORT_TTL
    )
    assert effective <= 1.0


def test_effective_threshold_uses_base_for_neutral_prompt() -> None:
    """A neutral medium-length statement should return close to the base threshold."""
    policy = ThresholdPolicy(0.95)
    # A plain descriptive sentence — not short, not long, no '?', no code, not volatile
    prompt = "The history of computing begins with Charles Babbage and Ada Lovelace."
    effective = policy.effective_threshold(
        prompt, default_ttl=_DEFAULT_TTL, short_ttl=_SHORT_TTL
    )
    # Expect exact base value (delta == 0) for this neutral prompt
    assert effective == pytest.approx(0.95, abs=0.001)


def test_effective_threshold_lower_than_base_for_volatile_question() -> None:
    policy = ThresholdPolicy(0.95)
    effective = policy.effective_threshold(
        "What's the current weather today?",
        default_ttl=_DEFAULT_TTL,
        short_ttl=_SHORT_TTL,
    )
    assert effective < 0.95


def test_effective_threshold_higher_than_base_for_long_code() -> None:
    policy = ThresholdPolicy(0.90)
    long_code = "```python\n" + " ".join(["variable_name"] * 90) + "\n```"
    effective = policy.effective_threshold(
        long_code, default_ttl=_DEFAULT_TTL, short_ttl=_SHORT_TTL
    )
    assert effective > 0.90


def test_effective_threshold_deterministic() -> None:
    """Same input always produces the same output."""
    policy = ThresholdPolicy(0.95)
    prompt = "What is today's stock price for Apple?"
    t1 = policy.effective_threshold(prompt, default_ttl=_DEFAULT_TTL, short_ttl=_SHORT_TTL)
    t2 = policy.effective_threshold(prompt, default_ttl=_DEFAULT_TTL, short_ttl=_SHORT_TTL)
    assert t1 == t2
