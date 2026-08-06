"""Vector read/write + top-k similarity query (FR1)."""

import os
import time

from redisvl.index import SearchIndex
from redisvl.query import VectorQuery

from app.core.embeddings import EMBEDDING_MODEL_VERSION
from app.store.redis_client import get_redis_client

# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

_RETURN_FIELDS = [
    "cache_key",
    "response_text",
    "original_prompt",
    "embedding_model_version",
    "created_at",
    "ttl_seconds",
    "hit_count",
]


class VectorStoreConnectionError(Exception):
    """Raised when the vector store (Redis) cannot be reached."""


def _make_schema(index_name: str) -> dict:
    """Build the redisvl schema dict for the given index name."""
    return {
        "index": {
            "name": index_name,
            "prefix": index_name,
            "storage_type": "hash",
        },
        "fields": [
            {"name": "cache_key", "type": "tag"},
            {
                "name": "embedding",
                "type": "vector",
                "attrs": {
                    "dims": 384,
                    "distance_metric": "cosine",
                    "algorithm": "flat",
                    "datatype": "float32",
                },
            },
            {"name": "response_text", "type": "text"},
            {"name": "original_prompt", "type": "text"},
            {"name": "embedding_model_version", "type": "tag"},
            {"name": "created_at", "type": "numeric"},
            {"name": "ttl_seconds", "type": "numeric"},
            {"name": "hit_count", "type": "numeric"},
        ],
    }


def _get_index() -> SearchIndex:
    """Return a SearchIndex bound to the current Redis client.

    Re-reads CACHE_INDEX_NAME each call so test fixtures can override it
    via monkeypatch.setenv without restarting the process.
    """
    index_name = os.environ.get("CACHE_INDEX_NAME", "dejavu_cache_v1")
    return SearchIndex.from_dict(_make_schema(index_name), redis_client=get_redis_client())


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def create_index_if_not_exists() -> None:
    """Create the vector index in Redis if it doesn't already exist.

    Safe to call on every startup -- no-op when the index is already present.
    """
    try:
        index = _get_index()
        if not index.exists():
            index.create(overwrite=False)
    except VectorStoreConnectionError:
        raise
    except Exception as exc:
        raise VectorStoreConnectionError(f"Failed to create index: {exc}") from exc


def store_entry(
    cache_key: str,
    embedding: list[float],
    response_text: str,
    original_prompt: str,
) -> None:
    """Persist a cache entry (embedding + metadata) into the vector store."""
    try:
        import numpy as np

        index = _get_index()
        record = {
            "cache_key": cache_key,
            "embedding": np.array(embedding, dtype="float32").tobytes(),
            "response_text": response_text,
            "original_prompt": original_prompt,
            "embedding_model_version": EMBEDDING_MODEL_VERSION,
            "created_at": int(time.time()),
            "ttl_seconds": 86400,
            "hit_count": 0,
        }
        index.load([record], id_field="cache_key")
    except VectorStoreConnectionError:
        raise
    except Exception as exc:
        raise VectorStoreConnectionError(f"Failed to store entry: {exc}") from exc


def query_top_k(embedding: list[float], k: int = 5) -> list[dict]:
    """Return the top-k most similar cached entries, sorted by descending score.

    Each result dict contains at least: cache_key, response_text, score.
    Score is cosine similarity (1 - cosine_distance), range 0–1.
    """
    try:
        index = _get_index()
        query = VectorQuery(
            vector=embedding,
            vector_field_name="embedding",
            return_fields=_RETURN_FIELDS,
            num_results=k,
            return_score=True,
            dtype="float32",
        )
        raw_results = index.query(query)

        results = []
        for item in raw_results:
            # redisvl returns cosine *distance*; convert to similarity.
            distance = float(item.get("vector_distance", 1.0))
            score = 1.0 - distance
            results.append(
                {
                    "cache_key": _decode(item.get("cache_key", "")),
                    "response_text": _decode(item.get("response_text", "")),
                    "original_prompt": _decode(item.get("original_prompt", "")),
                    "embedding_model_version": _decode(item.get("embedding_model_version", "")),
                    "created_at": _to_int(item.get("created_at", 0)),
                    "ttl_seconds": _to_int(item.get("ttl_seconds", 86400)),
                    "hit_count": _to_int(item.get("hit_count", 0)),
                    "score": score,
                }
            )

        results.sort(key=lambda x: x["score"], reverse=True)
        return results

    except VectorStoreConnectionError:
        raise
    except Exception as exc:
        raise VectorStoreConnectionError(f"Failed to query top-k: {exc}") from exc


def increment_hit_count(cache_key: str) -> None:
    """Atomically increment hit_count for the given cache_key hash entry.

    Best-effort: Redis errors are swallowed so a counter failure never
    breaks the response path.
    """
    try:
        index = _get_index()
        # The redisvl key is: <prefix>:<cache_key>
        prefix = index.prefix
        redis_key = f"{prefix}:{cache_key}".encode()
        get_redis_client().hincrby(redis_key, b"hit_count", 1)
    except Exception:
        pass  # non-critical; observability concern only


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _decode(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value) if value is not None else ""


def _to_int(value: object) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0
