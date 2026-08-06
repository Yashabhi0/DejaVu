"""Redis-based distributed locking to prevent cache stampede (FR3.5).

Single responsibility: acquire and release exclusive locks per cache key
so that when multiple identical requests arrive concurrently, only one
reaches the provider while the others wait briefly and retry the cache.

Design notes:
- Uses Redis SET NX EX for atomic lock acquisition with TTL.
- Lock keys are prefixed with `dejavu:lock:` to avoid collisions.
- Locks auto-expire after a short TTL (default 10s) to handle crashes.
- Release uses DEL with ownership check to avoid deleting another
  process's lock.
"""

import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from app.store.redis_client import get_redis_client

logger = logging.getLogger(__name__)

# Lock expiry: maximum time (seconds) a lock can be held before Redis
# automatically releases it.  Covers the provider call + cache write.
_LOCK_TTL_SECONDS = 10

# Lock wait: maximum time (seconds) a waiter will block hoping for the
# lock to be released. After this, the waiter gives up and calls the
# provider itself.
_LOCK_WAIT_TIMEOUT_SECONDS = 8


class LockAcquisitionTimeout(Exception):
    """Raised when a lock cannot be acquired within the wait timeout."""


@asynccontextmanager
async def acquire_lock(cache_key: str) -> AsyncGenerator[None, None]:
    """Acquire an exclusive lock for the given cache_key, or wait for it.

    Context manager usage:
        async with acquire_lock(cache_key):
            # critical section: call provider, store result
            ...
        # lock is released on exit (even on exception)

    Raises:
        LockAcquisitionTimeout: If the lock is held by another process for
            longer than _LOCK_WAIT_TIMEOUT_SECONDS.
    """
    redis = get_redis_client()
    lock_key = f"dejavu:lock:{cache_key}".encode()
    owner_id = uuid.uuid4().hex  # unique token for this acquisition

    acquired = False
    _t0 = time.time()

    # Try to acquire the lock in a spin loop with a short sleep.
    while time.time() - _t0 < _LOCK_WAIT_TIMEOUT_SECONDS:
        # SET NX EX is atomic: set lock_key=owner_id only if it doesn't
        # exist, and give it a TTL of _LOCK_TTL_SECONDS.
        acquired = redis.set(
            lock_key,
            owner_id.encode(),
            nx=True,  # only set if not exists
            ex=_LOCK_TTL_SECONDS,
        )
        if acquired:
            logger.debug(
                "Lock acquired: cache_key=%s owner=%s", cache_key[:16], owner_id[:8]
            )
            break

        # Lock is held by someone else; wait briefly and retry.
        await _async_sleep(0.05)  # 50ms

    if not acquired:
        elapsed = time.time() - _t0
        logger.warning(
            "Lock acquisition timeout after %.2fs: cache_key=%s",
            elapsed,
            cache_key[:16],
        )
        raise LockAcquisitionTimeout(
            f"Could not acquire lock for cache_key={cache_key[:16]}... within {_LOCK_WAIT_TIMEOUT_SECONDS}s"
        )

    try:
        yield
    finally:
        # Release the lock only if we still own it (guard against TTL expiry).
        try:
            _release_lock_if_owner(redis, lock_key, owner_id)
        except Exception as exc:
            # Best-effort release; never raise on cleanup.
            logger.warning("Lock release failed: %s", exc)


def _release_lock_if_owner(redis, lock_key: bytes, owner_id: str) -> None:
    """Delete lock_key only if its value matches owner_id.

    Uses Lua script for atomicity: GET + conditional DEL in a single
    Redis command prevents race conditions where the lock expires and
    another process acquires it before we can check.
    """
    lua_script = """
    if redis.call("GET", KEYS[1]) == ARGV[1] then
        return redis.call("DEL", KEYS[1])
    else
        return 0
    end
    """
    redis.eval(lua_script, 1, lock_key, owner_id.encode())


async def _async_sleep(seconds: float) -> None:
    """Sleep without blocking the event loop (asyncio.sleep)."""
    import asyncio

    await asyncio.sleep(seconds)
