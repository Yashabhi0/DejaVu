"""Tests for ttl_classifier.py — TTL rule-based classification (FR3.1).

All tests are pure unit tests: no Redis, no embeddings, no network calls.
"""

import pytest

from app.core.ttl_classifier import classify_ttl, is_volatile

# ---------------------------------------------------------------------------
# Constants matching ApiSettings defaults
# ---------------------------------------------------------------------------

_DEFAULT = 86400   # 24 h
_SHORT = 3600      # 1 h


# ---------------------------------------------------------------------------
# Stable / reusable prompts → default TTL
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("prompt", [
    "What is Python?",
    "Explain recursion to a beginner.",
    "Write a haiku about autumn.",
    "What is the capital of France?",
    "How do I reverse a linked list?",
    "Summarise the plot of Hamlet.",
    "What does the yield keyword do in Python?",
])
def test_stable_prompt_gets_default_ttl(prompt: str) -> None:
    assert classify_ttl(prompt, _DEFAULT, _SHORT) == _DEFAULT


# ---------------------------------------------------------------------------
# Volatile / current-information prompts → short TTL
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("prompt", [
    # Temporal deictic expressions
    "What happened today in the news?",
    "What is the weather forecast for tomorrow?",
    "What stocks went up this week?",
    "What's happening right now?",
    "Give me yesterday's scores.",
    # Explicit real-time / current-version queries
    "What is the current price of Bitcoin?",
    "What is the latest version of Python?",
    "Show me today's headlines.",
    "What's the live score of the game?",
    # Financial / crypto
    "What is the BTC exchange rate?",
    "How is the stock market doing recently?",
    # Weather
    "Will it rain today?",
    "What's the temperature outside?",
    # News / elections
    "What are the latest election results?",
    "Give me breaking news.",
    # Sports
    "What are the current Premier League standings?",
])
def test_volatile_prompt_gets_short_ttl(prompt: str) -> None:
    assert classify_ttl(prompt, _DEFAULT, _SHORT) == _SHORT


# ---------------------------------------------------------------------------
# is_volatile() convenience wrapper
# ---------------------------------------------------------------------------

def test_is_volatile_true_for_current_price() -> None:
    assert is_volatile("What is the current Bitcoin price?", _DEFAULT, _SHORT) is True


def test_is_volatile_false_for_stable_prompt() -> None:
    assert is_volatile("Explain quicksort.", _DEFAULT, _SHORT) is False


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

def test_empty_prompt_returns_default_ttl() -> None:
    assert classify_ttl("", _DEFAULT, _SHORT) == _DEFAULT


def test_whitespace_only_prompt_returns_default_ttl() -> None:
    assert classify_ttl("   \t\n  ", _DEFAULT, _SHORT) == _DEFAULT


def test_case_insensitive_today() -> None:
    assert classify_ttl("What happened TODAY?", _DEFAULT, _SHORT) == _SHORT


def test_case_insensitive_breaking_news() -> None:
    assert classify_ttl("BREAKING NEWS: something just happened", _DEFAULT, _SHORT) == _SHORT


def test_word_boundary_stock_not_triggered_by_woodstock() -> None:
    """'woodstock' contains 'stock' but should NOT be classified volatile."""
    # "woodstock" should not trigger the volatile 'stock' signal because
    # classify_ttl uses whole-word matching via \b boundaries.
    result = classify_ttl("Tell me about the Woodstock festival.", _DEFAULT, _SHORT)
    assert result == _DEFAULT


def test_word_boundary_weather_in_whether() -> None:
    """'whether' does not contain the word 'weather' — should be stable."""
    result = classify_ttl("I'm not sure whether to use Python or Go.", _DEFAULT, _SHORT)
    assert result == _DEFAULT


def test_deterministic_same_input_same_output() -> None:
    prompt = "What is the current stock price of Apple?"
    result1 = classify_ttl(prompt, _DEFAULT, _SHORT)
    result2 = classify_ttl(prompt, _DEFAULT, _SHORT)
    assert result1 == result2 == _SHORT


def test_custom_ttl_values_are_respected() -> None:
    """The classifier returns the caller-supplied values, not hardcoded ones."""
    assert classify_ttl("What is Python?", 7200, 900) == 7200
    assert classify_ttl("What is today's weather?", 7200, 900) == 900
