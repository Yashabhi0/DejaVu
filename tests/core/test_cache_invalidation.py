"""
Tests for FR3.2 — cache invalidation functions in cache_service.

Tests:
  - invalidate_by_key() returns True when entry exists
  - invalidate_by_key() returns False when entry absent
  - invalidate_all() returns count of deleted entries
  - invalidate_all() returns 0 on empty cache
  - Both functions propagate vector_store exceptions (non-swallowed)
  - delete_entry() and delete_all_entries() in vector_store

All tests mock vector_store layer — no real Redis required.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.cache_service import invalidate_all, invalidate_by_key


# ---------------------------------------------------------------------------
# invalidate_by_key()
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_invalidate_by_key_returns_true_when_deleted() -> None:
    with patch("app.core.cache_service.delete_entry", return_value=True) as mock_del:
        result = await invalidate_by_key("abc123")

    assert result is True
    mock_del.assert_called_once_with("abc123")


@pytest.mark.asyncio
async def test_invalidate_by_key_returns_false_when_not_found() -> None:
    with patch("app.core.cache_service.delete_entry", return_value=False) as mock_del:
        result = await invalidate_by_key("nonexistent")

    assert result is False
    mock_del.assert_called_once_with("nonexistent")


@pytest.mark.asyncio
async def test_invalidate_by_key_propagates_store_exception() -> None:
    with patch(
        "app.core.cache_service.delete_entry",
        side_effect=Exception("Redis unavailable"),
    ):
        with pytest.raises(Exception, match="Redis unavailable"):
            await invalidate_by_key("abc123")


@pytest.mark.asyncio
async def test_invalidate_by_key_works_with_full_sha256_key() -> None:
    """64-character hex SHA-256 keys are handled correctly."""
    sha256_key = "a" * 64
    with patch("app.core.cache_service.delete_entry", return_value=True) as mock_del:
        result = await invalidate_by_key(sha256_key)

    assert result is True
    mock_del.assert_called_once_with(sha256_key)


# ---------------------------------------------------------------------------
# invalidate_all()
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_invalidate_all_returns_deleted_count() -> None:
    with patch("app.core.cache_service.delete_all_entries", return_value=17) as mock_clear:
        result = await invalidate_all()

    assert result == 17
    mock_clear.assert_called_once()


@pytest.mark.asyncio
async def test_invalidate_all_returns_zero_for_empty_cache() -> None:
    with patch("app.core.cache_service.delete_all_entries", return_value=0):
        result = await invalidate_all()

    assert result == 0


@pytest.mark.asyncio
async def test_invalidate_all_propagates_store_exception() -> None:
    with patch(
        "app.core.cache_service.delete_all_entries",
        side_effect=Exception("Redis scan failed"),
    ):
        with pytest.raises(Exception, match="Redis scan failed"):
            await invalidate_all()


# ---------------------------------------------------------------------------
# vector_store.delete_entry() unit tests (mocked Redis)
# ---------------------------------------------------------------------------


def test_delete_entry_returns_true_when_key_exists() -> None:
    from app.store.vector_store import delete_entry

    mock_index = MagicMock()
    mock_index.prefix = "dejavu_cache_v1"

    mock_redis = MagicMock()
    mock_redis.delete = MagicMock(return_value=1)  # 1 key deleted

    with (
        patch("app.store.vector_store._get_index", return_value=mock_index),
        patch("app.store.vector_store.get_redis_client", return_value=mock_redis),
    ):
        result = delete_entry("abc123")

    assert result is True
    mock_redis.delete.assert_called_once_with(b"dejavu_cache_v1:abc123")


def test_delete_entry_returns_false_when_key_absent() -> None:
    from app.store.vector_store import delete_entry

    mock_index = MagicMock()
    mock_index.prefix = "dejavu_cache_v1"

    mock_redis = MagicMock()
    mock_redis.delete = MagicMock(return_value=0)  # 0 keys deleted

    with (
        patch("app.store.vector_store._get_index", return_value=mock_index),
        patch("app.store.vector_store.get_redis_client", return_value=mock_redis),
    ):
        result = delete_entry("missing-key")

    assert result is False


def test_delete_all_entries_scans_and_deletes() -> None:
    from app.store.vector_store import delete_all_entries

    mock_index = MagicMock()
    mock_index.prefix = "myindex"

    mock_redis = MagicMock()
    # Simulate two scan pages: first returns cursor=5 + 3 keys, second cursor=0 + 2 keys
    mock_redis.scan = MagicMock(
        side_effect=[
            (5, [b"myindex:k1", b"myindex:k2", b"myindex:k3"]),
            (0, [b"myindex:k4", b"myindex:k5"]),
        ]
    )
    mock_redis.delete = MagicMock(side_effect=[3, 2])  # deletes in two batches

    with (
        patch("app.store.vector_store._get_index", return_value=mock_index),
        patch("app.store.vector_store.get_redis_client", return_value=mock_redis),
    ):
        count = delete_all_entries()

    assert count == 5
    assert mock_redis.scan.call_count == 2
    assert mock_redis.delete.call_count == 2


def test_delete_all_entries_returns_zero_on_empty_cache() -> None:
    from app.store.vector_store import delete_all_entries

    mock_index = MagicMock()
    mock_index.prefix = "myindex"

    mock_redis = MagicMock()
    mock_redis.scan = MagicMock(return_value=(0, []))  # no keys
    mock_redis.delete = MagicMock(return_value=0)

    with (
        patch("app.store.vector_store._get_index", return_value=mock_index),
        patch("app.store.vector_store.get_redis_client", return_value=mock_redis),
    ):
        count = delete_all_entries()

    assert count == 0
    mock_redis.delete.assert_not_called()
