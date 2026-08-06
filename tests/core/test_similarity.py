"""
Tests for similarity.py -- top-5 nearest-neighbor lookup and threshold logic.

Requires a Redis Cloud instance with RediSearch/vector search enabled.
URL is read from the REDIS_URL environment variable.
Each test uses an isolated index (dejavu_cache_test) that is created before
the test and deleted from Redis Cloud afterwards.
"""

import pytest

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

TEST_INDEX = "dejavu_cache_test"


@pytest.fixture(autouse=True)
def isolated_index(monkeypatch):
    """Point all store/similarity operations at the test index and clean up."""
    monkeypatch.setenv("CACHE_INDEX_NAME", TEST_INDEX)
    monkeypatch.setenv("SIMILARITY_THRESHOLD_DEFAULT", "0.95")

    # Force a fresh Redis client for the test index (reset module singleton).
    import app.store.redis_client as rc_mod
    rc_mod._client = None

    from app.store.vector_store import create_index_if_not_exists, _get_index

    create_index_if_not_exists()

    yield

    # Teardown: drop the test index and all its keys from Redis Cloud.
    try:
        _get_index().delete(drop=True)
    except Exception:
        pass

    # Reset the Redis client singleton after each test.
    rc_mod._client = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _store(prompt: str, response: str) -> None:
    from app.core.embeddings import embed_text
    from app.core.normalization import normalize_text
    from app.core.cache_key import build_cache_key
    from app.store.vector_store import store_entry

    vec = embed_text(normalize_text(prompt))
    key = build_cache_key("", "test-model", 0.7, 512)
    store_entry(key, vec, response, prompt)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_no_match_returns_none():
    """Empty cache -> find_cache_hit should return None."""
    from app.core.embeddings import embed_text
    from app.core.normalization import normalize_text
    from app.core.similarity import find_cache_hit

    vec = embed_text(normalize_text("What is the capital of France?"))
    result = find_cache_hit(vec)
    assert result is None


def test_near_identical_returns_hit():
    """
    Store a response for 'What is Python?', then query with a near-identical
    rewording 'What's Python?' (case/punctuation difference only).
    normalize_text() reduces both to 'what is python' / 'what's python',
    which embed to virtually the same vector -> score ~1.0 -> hit at 0.95.
    """
    from app.core.embeddings import embed_text
    from app.core.normalization import normalize_text
    from app.core.similarity import find_cache_hit

    _store("What is Python?", "Python is a programming language...")

    vec = embed_text(normalize_text("What's Python?"))
    result = find_cache_hit(vec)  # uses default 0.95 threshold

    assert result is not None
    assert result["response_text"] == "Python is a programming language..."
    assert result["score"] >= 0.95


def test_paraphrase_miss_at_default_threshold():
    """
    'Explain Python to me' is a genuine paraphrase of 'What is Python?' --
    MiniLM scores it ~0.82, which is correctly BELOW the 0.95 default.

    This documents that paraphrase-level matches are intentional misses at
    the default threshold. Near-miss/threshold tuning is a Stage 3 concern.
    """
    from app.core.embeddings import embed_text
    from app.core.normalization import normalize_text
    from app.core.similarity import find_cache_hit

    _store("What is Python?", "Python is a programming language...")

    vec = embed_text(normalize_text("Explain Python to me"))
    result = find_cache_hit(vec)  # default 0.95 threshold

    assert result is None


def test_high_threshold_rejects_similar_but_not_identical():
    """
    With threshold=0.999, even a very close but non-identical prompt
    should NOT be a cache hit.
    """
    from app.core.embeddings import embed_text
    from app.core.normalization import normalize_text
    from app.core.similarity import find_cache_hit

    _store("What is Python?", "Python is a programming language...")

    vec = embed_text(normalize_text("What's Python?"))
    result = find_cache_hit(vec, threshold=0.999)

    assert result is None


def test_exact_same_text_hits_at_default_threshold():
    """
    Embedding the exact same normalized text produces a score ~1.0,
    well above the 0.95 default threshold.
    """
    from app.core.embeddings import embed_text
    from app.core.normalization import normalize_text
    from app.core.similarity import find_cache_hit

    prompt = "What is Python?"
    _store(prompt, "Python is a programming language...")

    vec = embed_text(normalize_text(prompt))
    result = find_cache_hit(vec)  # uses default 0.95 threshold

    assert result is not None
    assert result["score"] >= 0.95
