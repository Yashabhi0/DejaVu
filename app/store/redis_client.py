"""Redis connection/session management."""

import redis as redis_lib

from app.config import get_settings


# Module-level singleton -- created once, reused across calls.
_client: redis_lib.Redis | None = None


def get_redis_client() -> redis_lib.Redis:
    """
    Return a singleton Redis client.

    The Redis URL is loaded through the application's centralized
    ApiSettings configuration. Supports both redis:// and rediss://
    schemes via Redis.from_url().

    decode_responses=False so raw bytes are preserved for vector payloads.
    """
    global _client

    if _client is None:
        url = get_settings().redis_url

        _client = redis_lib.Redis.from_url(
            url,
            decode_responses=False,
        )

    return _client


def ping() -> bool:
    """
    Check Redis connectivity. Never raises -- returns False on any error.
    """
    try:
        return get_redis_client().ping()
    except Exception:
        return False