"""Redis connection/session management."""

import os

import redis as redis_lib

# Module-level singleton -- created once, reused across calls.
_client: redis_lib.Redis | None = None


def get_redis_client() -> redis_lib.Redis:
    """
    Return a singleton Redis client.

    URL read from env var REDIS_URL (Redis Cloud connection string).
    Supports both redis:// and rediss:// schemes via Redis.from_url().
    decode_responses=False so raw bytes are preserved for vector payloads.
    """
    global _client
    if _client is None:
        url = os.environ.get("REDIS_URL")
        if not url:
            raise RuntimeError("REDIS_URL environment variable is not set")
        _client = redis_lib.Redis.from_url(url, decode_responses=False)
    return _client


def ping() -> bool:
    """
    Check Redis connectivity. Never raises -- returns False on any error.
    """
    try:
        return get_redis_client().ping()
    except Exception:
        return False
