"""
Groq pricing configuration for cost calculations (FR4.1).

Single responsibility: centralize all LLM provider pricing so it's easy
to update when rates change.
"""

from __future__ import annotations

# Groq pricing per 1M tokens (as of 2026-08)
# https://console.groq.com/keys
_GROQ_PRICING: dict[str, dict[str, float]] = {
    # llama-3.3-70b-versatile
    "llama-3.3-70b-versatile": {
        "input_usd_per_1m": 0.59,
        "output_usd_per_1m": 0.79,
    },
    # llama-3.1-70b-versatile (fallback for older model names)
    "llama-3.1-70b-versatile": {
        "input_usd_per_1m": 0.59,
        "output_usd_per_1m": 0.79,
    },
    # llama-3.1-8b-instant
    "llama-3.1-8b-instant": {
        "input_usd_per_1m": 0.05,
        "output_usd_per_1m": 0.08,
    },
    # mixtral-8x7b-32768
    "mixtral-8x7b-32768": {
        "input_usd_per_1m": 0.27,
        "output_usd_per_1m": 0.81,
    },
}


def get_pricing(model: str) -> dict[str, float] | None:
    """Return input/output pricing for a model, or None if not found.

    Args:
        model: Model ID (e.g. "llama-3.3-70b-versatile").

    Returns:
        Dict with "input_usd_per_1m" and "output_usd_per_1m", or None.
    """
    return _GROQ_PRICING.get(model)


def calculate_cost_usd(
    model: str,
    input_tokens: int | None,
    output_tokens: int | None,
) -> float:
    """Calculate USD cost for a request based on actual token counts.

    Args:
        model: Model ID.
        input_tokens: Number of input tokens (prompt), or None.
        output_tokens: Number of output tokens (completion), or None.

    Returns:
        Cost in USD. Returns 0.0 if pricing not found or tokens unavailable.
    """
    pricing = get_pricing(model)
    if not pricing:
        return 0.0

    cost = 0.0
    if input_tokens is not None and input_tokens > 0:
        cost += (input_tokens / 1_000_000.0) * pricing["input_usd_per_1m"]
    if output_tokens is not None and output_tokens > 0:
        cost += (output_tokens / 1_000_000.0) * pricing["output_usd_per_1m"]

    return cost
