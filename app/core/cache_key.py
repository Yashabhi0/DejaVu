"""Cache key composition: system prompt hash + params + model (FR1.6)."""

import hashlib


def build_cache_key(
    system_prompt: str,
    model: str,
    temperature: float,
    max_tokens: int,
) -> str:
    """
    Build a deterministic SHA-256 cache key from request parameters.

    Digest of: system_prompt + model + str(temperature) + str(max_tokens).
    No randomness -- identical inputs always produce the same key.
    """
    raw = system_prompt + model + str(temperature) + str(max_tokens)
    return hashlib.sha256(raw.encode()).hexdigest()
