"""Vector read/write + top-k similarity query (FR1)."""

import logging
import os
import time

from redisvl.index import SearchIndex
from redisvl.query import VectorQuery

from app.core.embeddings import EMBEDDING_MODEL_VERSION
from app.store.redis_client import get_redis_client

logger = logging.getLogger(__name__)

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
    "input_tokens",
    "output_tokens",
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
            {"name": "input_tokens", "type": "numeric"},
            {"name": "output_tokens", "type": "numeric"},
        ],
    }


def get_current_index_name() -> str:
    """Return the active index name, tied to EMBEDDING_MODEL_VERSION unless overridden via CACHE_INDEX_NAME."""
    env_name = os.environ.get("CACHE_INDEX_NAME")
    if env_name:
        return env_name
    version_slug = EMBEDDING_MODEL_VERSION.replace("-", "_")
    return f"dejavu_cache_{version_slug}"


def _get_index(name: str | None = None) -> SearchIndex:
    """Return a SearchIndex bound to the current Redis client."""
    index_name = name or get_current_index_name()
    return SearchIndex.from_dict(_make_schema(index_name), redis_client=get_redis_client())


def index_exists(name: str) -> bool:
    """Return True if the specified index exists in Redis."""
    try:
        idx = _get_index(name)
        return idx.exists()
    except Exception:
        return False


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
    ttl_seconds: int = 86400,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    target_index_name: str | None = None,
) -> None:
    """Persist a cache entry (embedding + metadata) into the vector store.

    Args:
        cache_key:      Deterministic key built from request parameters.
        embedding:      384-dim float32 vector for the prompt.
        response_text:  The provider response to cache.
        original_prompt: The raw user prompt (stored for observability).
        ttl_seconds:    TTL for this entry in seconds.
        input_tokens:   Number of input tokens from provider usage (optional).
        output_tokens:  Number of output tokens from provider usage (optional).
        target_index_name: Optional explicit index target (defaults to current index).
    """
    try:
        import numpy as np

        index = _get_index(target_index_name)
        if not index.exists():
            index.create(overwrite=False)

        record = {
            "cache_key": cache_key,
            "embedding": np.array(embedding, dtype="float32").tobytes(),
            "response_text": response_text,
            "original_prompt": original_prompt,
            "embedding_model_version": EMBEDDING_MODEL_VERSION,
            "created_at": int(time.time()),
            "ttl_seconds": ttl_seconds,
            "hit_count": 0,
            "input_tokens": input_tokens or 0,
            "output_tokens": output_tokens or 0,
        }
        index.load([record], id_field="cache_key")
        if ttl_seconds > 0:
            redis_key = f"{index.prefix}:{cache_key}".encode()
            get_redis_client().expire(redis_key, ttl_seconds)
    except VectorStoreConnectionError:
        raise
    except Exception as exc:
        raise VectorStoreConnectionError(f"Failed to store entry: {exc}") from exc


def query_top_k(embedding: list[float], k: int = 5, index_name: str | None = None) -> list[dict]:
    """Return the top-k most similar cached entries, sorted by descending score."""
    try:
        index = _get_index(index_name)
        if not index.exists():
            return []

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
            
            input_tokens_raw = item.get("input_tokens")
            output_tokens_raw = item.get("output_tokens")
            input_tokens = int(input_tokens_raw) if input_tokens_raw else None
            output_tokens = int(output_tokens_raw) if output_tokens_raw else None
            
            results.append(
                {
                    "cache_key": _decode(item.get("cache_key", "")),
                    "response_text": _decode(item.get("response_text", "")),
                    "original_prompt": _decode(item.get("original_prompt", "")),
                    "embedding_model_version": _decode(item.get("embedding_model_version", "")),
                    "created_at": _to_int(item.get("created_at", 0)),
                    "ttl_seconds": _to_int(item.get("ttl_seconds", 86400)),
                    "hit_count": _to_int(item.get("hit_count", 0)),
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "score": score,
                }
            )

        results.sort(key=lambda x: x["score"], reverse=True)
        return results

    except VectorStoreConnectionError:
        raise
    except Exception as exc:
        raise VectorStoreConnectionError(f"Failed to query top-k: {exc}") from exc


def query_top_k_dual(
    embedding: list[float],
    k: int = 5,
    previous_index_name: str | None = None,
) -> list[dict]:
    """Query current index and (if provided) previous index (FR6.2). Merge and rank results."""
    primary_results = query_top_k(embedding, k=k)

    if not previous_index_name or previous_index_name == get_current_index_name():
        return primary_results

    if not index_exists(previous_index_name):
        return primary_results

    try:
        sec_results = query_top_k(embedding, k=k, index_name=previous_index_name)
    except Exception as exc:
        logger.warning("Dual-index lookup on previous index '%s' failed: %s", previous_index_name, exc)
        return primary_results

    combined_map: dict[str, dict] = {}
    for res in sec_results:
        combined_map[res["cache_key"]] = res
    for res in primary_results:
        combined_map[res["cache_key"]] = res

    merged = list(combined_map.values())
    merged.sort(key=lambda x: x["score"], reverse=True)
    return merged[:k]


def drop_index_and_keys(index_name: str) -> bool:
    """Safely drop a specified vector index and purge all its prefixed keys (FR6.5).

    Refuses to delete the currently active index.
    """
    current_name = get_current_index_name()
    if index_name == current_name:
        raise ValueError(f"Refusing to drop current active index: '{index_name}'")

    try:
        redis_client = get_redis_client()
        idx = _get_index(index_name)
        if idx.exists():
            idx.delete(drop_keys=True)
            logger.info("Atomic old-index drop succeeded for index: %s", index_name)
            return True
        logger.info("Index '%s' did not exist when attempting drop", index_name)
        return False
    except VectorStoreConnectionError:
        raise
    except Exception as exc:
        raise VectorStoreConnectionError(f"Failed to drop index '{index_name}': {exc}") from exc


def delete_entry(cache_key: str) -> bool:
    """Delete a single cache entry by its exact cache_key.

    Returns:
        True if the entry existed and was deleted, False if it was not found.
    """
    try:
        index = _get_index()
        prefix = index.prefix
        redis_key = f"{prefix}:{cache_key}".encode()
        deleted = get_redis_client().delete(redis_key)
        return bool(deleted)
    except VectorStoreConnectionError:
        raise
    except Exception as exc:
        raise VectorStoreConnectionError(f"Failed to delete entry: {exc}") from exc


def delete_all_entries() -> int:
    """Delete every entry in the cache index.

    Returns:
        Number of keys deleted (best-effort count; 0 on an empty cache).
    """
    try:
        index = _get_index()
        prefix = index.prefix
        redis = get_redis_client()
        # Scan for all keys matching the index prefix and delete in batches.
        cursor = 0
        total_deleted = 0
        pattern = f"{prefix}:*".encode()
        while True:
            cursor, keys = redis.scan(cursor, match=pattern, count=500)
            if keys:
                total_deleted += redis.delete(*keys)
            if cursor == 0:
                break
        logger.info("Cache cleared: %d entries deleted", total_deleted)
        return total_deleted
    except VectorStoreConnectionError:
        raise
    except Exception as exc:
        raise VectorStoreConnectionError(f"Failed to clear cache: {exc}") from exc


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
