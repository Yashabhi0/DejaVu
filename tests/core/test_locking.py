"""Tests for locking.py -- distributed lock behavior."""

import asyncio
import time

import pytest

from app.core.locking import LockAcquisitionTimeout, acquire_lock


@pytest.fixture(autouse=True)
def isolated_redis(monkeypatch):
    """Reset Redis client singleton before each test."""
    import app.store.redis_client as rc_mod

    rc_mod._client = None
    yield
    rc_mod._client = None


@pytest.mark.asyncio
async def test_lock_can_be_acquired_and_released():
    """Basic lock acquisition and release."""
    cache_key = "test_basic_lock"

    async with acquire_lock(cache_key):
        # Inside the critical section
        pass

    # Lock should be released; re-acquiring should succeed immediately.
    async with acquire_lock(cache_key):
        pass


@pytest.mark.asyncio
async def test_concurrent_requests_wait_for_lock():
    """When two coroutines compete for the same lock, one waits for the other."""
    cache_key = "test_concurrent"
    results = []

    async def worker(worker_id: int):
        async with acquire_lock(cache_key):
            results.append(f"start_{worker_id}")
            await asyncio.sleep(0.1)  # simulate work
            results.append(f"end_{worker_id}")

    # Launch two workers concurrently.
    await asyncio.gather(worker(1), worker(2))

    # One worker must complete before the other starts (no interleaving).
    assert results in [
        ["start_1", "end_1", "start_2", "end_2"],
        ["start_2", "end_2", "start_1", "end_1"],
    ]


@pytest.mark.asyncio
async def test_lock_timeout_raises_exception():
    """If a lock is held too long, waiters raise LockAcquisitionTimeout."""
    cache_key = "test_timeout"

    # Artificially lower the timeout for this test by monkeypatching.
    import app.core.locking as locking_mod

    original_timeout = locking_mod._LOCK_WAIT_TIMEOUT_SECONDS
    locking_mod._LOCK_WAIT_TIMEOUT_SECONDS = 0.2

    async def hold_lock_forever():
        async with acquire_lock(cache_key):
            await asyncio.sleep(10)  # intentionally long

    async def try_acquire():
        async with acquire_lock(cache_key):
            pass

    try:
        holder = asyncio.create_task(hold_lock_forever())
        await asyncio.sleep(0.05)  # let holder acquire first

        with pytest.raises(LockAcquisitionTimeout):
            await try_acquire()

        holder.cancel()
        try:
            await holder
        except asyncio.CancelledError:
            pass

    finally:
        locking_mod._LOCK_WAIT_TIMEOUT_SECONDS = original_timeout


@pytest.mark.asyncio
async def test_lock_released_on_exception():
    """Lock is released even when an exception occurs inside the critical section."""
    cache_key = "test_exception"

    try:
        async with acquire_lock(cache_key):
            raise ValueError("intentional error")
    except ValueError:
        pass

    # Lock should be released; re-acquiring should succeed.
    async with acquire_lock(cache_key):
        pass


@pytest.mark.asyncio
async def test_different_keys_do_not_block():
    """Locks on different cache keys do not interfere with each other."""
    results = []

    async def worker(key: str, worker_id: int):
        async with acquire_lock(key):
            results.append(f"start_{worker_id}")
            await asyncio.sleep(0.05)
            results.append(f"end_{worker_id}")

    # Launch workers with different keys concurrently.
    await asyncio.gather(worker("key_a", 1), worker("key_b", 2))

    # Both should run concurrently (interleaving is allowed).
    assert "start_1" in results
    assert "start_2" in results
    assert "end_1" in results
    assert "end_2" in results
