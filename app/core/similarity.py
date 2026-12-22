"""Top-5 nearest-neighbor lookup + hit/miss threshold logic (FR1.3-1.4)."""

import os

from app.store.vector_store import query_top_k

_DEFAULT_THRESHOLD = float(os.environ.get("SIMILARITY_THRESHOLD_DEFAULT", "0.92"))


def find_cache_hit(
    prompt_embedding: list[float],
    threshold: float | None = None,
) -> dict | None:
    """Look up the cache for a semantically similar stored prompt.

    Calls ``query_top_k(k=5)``, picks the candidate with the highest similarity
    score, and returns it only if that score is >= ``threshold``.

    Does NOT call the embedding model -- the caller must provide the embedding.

    Args:
        prompt_embedding: Pre-computed 384-dim vector for the incoming prompt.
        threshold: Minimum cosine similarity to count as a hit. Falls back to
            the ``SIMILARITY_THRESHOLD_DEFAULT`` env var, then ``0.92``.

    Returns:
        The best-matching cache entry dict (with at minimum ``cache_key``,
        ``response_text``, and ``score`` keys), or ``None`` if no hit.
    """
    if threshold is None:
        threshold = float(os.environ.get("SIMILARITY_THRESHOLD_DEFAULT", str(_DEFAULT_THRESHOLD)))

    candidates = query_top_k(prompt_embedding, k=5)
    if not candidates:
        return None

    best = candidates[0]  # already sorted descending by score
    if best["score"] >= threshold:
        return best
    return None
