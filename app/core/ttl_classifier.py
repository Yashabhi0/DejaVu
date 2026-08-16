"""Rule-based TTL classifier (FR3.1).

Single responsibility: inspect a prompt and decide whether it contains
volatile / current-information signals that warrant a short TTL, or
whether it is a stable, reusable prompt that can use the default TTL.

Design rules:
- Fully deterministic — no randomness, no ML, no network calls.
- Independently testable — pure function, no side effects.
- Uses the two TTL values already defined in ApiSettings:
    cache_ttl_default_seconds  (default 86 400 s / 24 h)
    cache_ttl_short_seconds    (default  3 600 s /  1 h)
- Callers pass those values in; no direct dependency on settings here.
"""

from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# Volatile-signal keyword sets
# ---------------------------------------------------------------------------

# Temporal adverbs / deictic expressions that anchor the prompt to "now".
_TEMPORAL_PHRASES: frozenset[str] = frozenset(
    {
        "today",
        "tonight",
        "yesterday",
        "tomorrow",
        "this week",
        "this month",
        "this year",
        "last week",
        "last month",
        "last year",
        "next week",
        "next month",
        "next year",
        "right now",
        "currently",
        "at the moment",
        "as of now",
        "as of today",
        "recent",
        "recently",
        "latest",
        "just now",
        "breaking",
        "live",
    }
)

# Topic domains that change frequently.
_VOLATILE_TOPIC_WORDS: frozenset[str] = frozenset(
    {
        # Finance / crypto
        "stock",
        "stocks",
        "share price",
        "market cap",
        "bitcoin",
        "btc",
        "ethereum",
        "eth",
        "crypto",
        "cryptocurrency",
        "forex",
        "exchange rate",
        "interest rate",
        # Sports
        "score",
        "standings",
        "leaderboard",
        "fixture",
        "match result",
        "game result",
        # News / events
        "news",
        "headline",
        "breaking news",
        "election",
        "election result",
        "poll",
        # Weather
        "weather",
        "forecast",
        "temperature",
        "rain",
        "snow",
        "wind speed",
        # Version / release
        "latest version",
        "current version",
        "new release",
        "release notes",
        "changelog",
    }
)

# Patterns that explicitly ask for real-time data.
_REALTIME_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\bwhat (is|are) (the )?(current|latest|today['\u2019]?s|live)\b", re.IGNORECASE),
    re.compile(r"\b(current|latest|live|real-?time)\s+(price|rate|score|status|news)\b", re.IGNORECASE),
    re.compile(r"\bwhat['\u2019]?s (happening|going on|the news|the score)\b", re.IGNORECASE),
    re.compile(r"\bright now\b", re.IGNORECASE),
    re.compile(r"\bas of (today|now|this (week|month|year))\b", re.IGNORECASE),
]

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

_WORD_BOUNDARY = re.compile(r"\b")


def classify_ttl(
    prompt: str,
    default_ttl: int,
    short_ttl: int,
) -> int:
    """Return the appropriate TTL (seconds) for caching a response to *prompt*.

    Args:
        prompt:      The user's raw or normalised prompt text.
        default_ttl: TTL for stable prompts (from ApiSettings.cache_ttl_default_seconds).
        short_ttl:   TTL for volatile prompts  (from ApiSettings.cache_ttl_short_seconds).

    Returns:
        ``short_ttl``   when the prompt contains volatile / temporal signals.
        ``default_ttl`` otherwise.
    """
    if not prompt or not prompt.strip():
        return default_ttl

    lower = prompt.lower()

    # 1. Regex pattern check — fastest to short-circuit volatile cases.
    for pattern in _REALTIME_PATTERNS:
        if pattern.search(lower):
            return short_ttl

    # 2. Temporal phrase check (whole-word / phrase match).
    for phrase in _TEMPORAL_PHRASES:
        # Use word-boundary aware matching for single-word phrases;
        # for multi-word phrases a simple "in" check is sufficient.
        if " " in phrase:
            if phrase in lower:
                return short_ttl
        else:
            if re.search(r"\b" + re.escape(phrase) + r"\b", lower):
                return short_ttl

    # 3. Volatile topic word check (whole-word match).
    for word in _VOLATILE_TOPIC_WORDS:
        if " " in word:
            if word in lower:
                return short_ttl
        else:
            if re.search(r"\b" + re.escape(word) + r"\b", lower):
                return short_ttl

    return default_ttl


def is_volatile(prompt: str, default_ttl: int, short_ttl: int) -> bool:
    """Return True if *prompt* is classified as volatile (would get a short TTL).

    Convenience wrapper around :func:`classify_ttl` for use in tests and
    logging without caring about the exact TTL value.
    """
    return classify_ttl(prompt, default_ttl, short_ttl) == short_ttl
