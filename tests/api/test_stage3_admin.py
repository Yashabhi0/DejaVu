"""
Tests for Stage 3 admin endpoints (FR3.2, FR3.3).

Covers:
  FR3.2 — DELETE /admin/cache/entry/{cache_key}  (invalidate single entry)
          DELETE /admin/cache                     (clear entire cache)
  FR3.3 — GET  /admin/threshold                  (read current threshold)
          PUT  /admin/threshold                  (update threshold)

Injection strategy:
  - cache_service functions are patched at the app.api.admin module level.
  - ThresholdPolicy is injected via set_policy() so no Redis is needed.
  - No authentication on Stage 3 routes (that belongs to Stage 6).
  - _CACHE_AVAILABLE and _POLICY_AVAILABLE are patched to True.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.config import ApiSettings, get_settings
from app.core.threshold_policy import ThresholdPolicy, reset_policy, set_policy
from app.main import app

# ── Shared settings override ────────────────────────────────────────────

_TEST_SETTINGS = ApiSettings(
    groq_api_key="test-key",
    redis_url="redis://localhost:6379",
    similarity_threshold_default=0.95,
    cache_ttl_default_seconds=86400,
    cache_ttl_short_seconds=3600,
    session_secret_key="test-session-secret-32-chars-long!!",
    session_ttl_seconds=3600,
)


@pytest.fixture(autouse=True)
def _override_settings():
    app.dependency_overrides[get_settings] = lambda: _TEST_SETTINGS
    yield
    app.dependency_overrides.pop(get_settings, None)


@pytest.fixture(autouse=True)
def _fresh_policy():
    """Reset and inject a fresh ThresholdPolicy for each test."""
    reset_policy()
    policy = ThresholdPolicy(0.95)
    set_policy(policy)
    yield
    reset_policy()


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app, raise_server_exceptions=True)


# ===========================================================================
# FR3.2 — DELETE /admin/cache/entry/{cache_key}
# ===========================================================================


def test_invalidate_entry_returns_deleted_true(client: TestClient) -> None:
    """When the cache_key exists, deleted=True is returned."""
    mock_fn = AsyncMock(return_value=True)
    with (
        patch("app.api.admin._CACHE_AVAILABLE", True),
        patch("app.api.admin._cache_invalidate_by_key", mock_fn),
    ):
        resp = client.delete("/admin/cache/entry/abc123")

    assert resp.status_code == 200
    body = resp.json()
    assert body["deleted"] is True
    assert body["cache_key"] == "abc123"
    mock_fn.assert_called_once_with("abc123")


def test_invalidate_entry_returns_deleted_false_when_not_found(client: TestClient) -> None:
    """When the cache_key does not exist, deleted=False is returned (not 404)."""
    mock_fn = AsyncMock(return_value=False)
    with (
        patch("app.api.admin._CACHE_AVAILABLE", True),
        patch("app.api.admin._cache_invalidate_by_key", mock_fn),
    ):
        resp = client.delete("/admin/cache/entry/nonexistent-key")

    assert resp.status_code == 200
    assert resp.json()["deleted"] is False


def test_invalidate_entry_returns_503_when_cache_unavailable(client: TestClient) -> None:
    with patch("app.api.admin._CACHE_AVAILABLE", False):
        resp = client.delete("/admin/cache/entry/abc123")
    assert resp.status_code == 503


def test_invalidate_entry_returns_500_on_service_exception(client: TestClient) -> None:
    mock_fn = AsyncMock(side_effect=RuntimeError("Redis exploded"))
    with (
        patch("app.api.admin._CACHE_AVAILABLE", True),
        patch("app.api.admin._cache_invalidate_by_key", mock_fn),
    ):
        resp = client.delete("/admin/cache/entry/badkey")
    assert resp.status_code == 500


# ===========================================================================
# FR3.2 — DELETE /admin/cache
# ===========================================================================


def test_clear_cache_returns_deleted_count(client: TestClient) -> None:
    """Full cache clear returns deleted_count and status='cache_cleared'."""
    mock_fn = AsyncMock(return_value=42)
    with (
        patch("app.api.admin._CACHE_AVAILABLE", True),
        patch("app.api.admin._cache_invalidate_all", mock_fn),
    ):
        resp = client.delete("/admin/cache")

    assert resp.status_code == 200
    body = resp.json()
    assert body["deleted_count"] == 42
    assert body["status"] == "cache_cleared"
    mock_fn.assert_called_once()


def test_clear_cache_works_when_cache_is_empty(client: TestClient) -> None:
    mock_fn = AsyncMock(return_value=0)
    with (
        patch("app.api.admin._CACHE_AVAILABLE", True),
        patch("app.api.admin._cache_invalidate_all", mock_fn),
    ):
        resp = client.delete("/admin/cache")

    assert resp.status_code == 200
    assert resp.json()["deleted_count"] == 0


def test_clear_cache_returns_503_when_unavailable(client: TestClient) -> None:
    with patch("app.api.admin._CACHE_AVAILABLE", False):
        resp = client.delete("/admin/cache")
    assert resp.status_code == 503


def test_clear_cache_returns_500_on_service_exception(client: TestClient) -> None:
    mock_fn = AsyncMock(side_effect=RuntimeError("Redis unavailable"))
    with (
        patch("app.api.admin._CACHE_AVAILABLE", True),
        patch("app.api.admin._cache_invalidate_all", mock_fn),
    ):
        resp = client.delete("/admin/cache")
    assert resp.status_code == 500


# ===========================================================================
# FR3.3 — GET /admin/threshold
# ===========================================================================


def test_get_threshold_returns_current_value(client: TestClient) -> None:
    """GET /admin/threshold returns the current base threshold."""
    with patch("app.api.admin._POLICY_AVAILABLE", True):
        resp = client.get("/admin/threshold")

    assert resp.status_code == 200
    body = resp.json()
    assert "threshold" in body
    assert abs(body["threshold"] - 0.95) < 1e-6


def test_get_threshold_returns_updated_value_after_set(client: TestClient) -> None:
    """After updating the policy, GET returns the new value."""
    from app.core.threshold_policy import get_policy

    # Manually update the policy used by the test
    policy = get_policy()

    async def _do_set():
        await policy.set_threshold(0.80)

    import asyncio
    asyncio.run(_do_set())

    with patch("app.api.admin._POLICY_AVAILABLE", True):
        resp = client.get("/admin/threshold")

    assert resp.status_code == 200
    assert abs(resp.json()["threshold"] - 0.80) < 1e-6


def test_get_threshold_returns_503_when_unavailable(client: TestClient) -> None:
    with patch("app.api.admin._POLICY_AVAILABLE", False):
        resp = client.get("/admin/threshold")
    assert resp.status_code == 503


# ===========================================================================
# FR3.3 — PUT /admin/threshold
# ===========================================================================


def test_update_threshold_returns_previous_and_current(client: TestClient) -> None:
    """PUT /admin/threshold returns both previous and new threshold."""
    with (
        patch("app.api.admin._POLICY_AVAILABLE", True),
        patch("app.core.threshold_policy.ThresholdPolicy.persist_to_redis", new=AsyncMock()),
    ):
        resp = client.put("/admin/threshold", json={"threshold": 0.85})

    assert resp.status_code == 200
    body = resp.json()
    assert abs(body["previous"] - 0.95) < 1e-6
    assert abs(body["current"] - 0.85) < 1e-6


def test_update_threshold_actually_changes_value(client: TestClient) -> None:
    """After PUT, the policy's base_threshold is the new value."""
    from app.core.threshold_policy import get_policy

    with (
        patch("app.api.admin._POLICY_AVAILABLE", True),
        patch("app.core.threshold_policy.ThresholdPolicy.persist_to_redis", new=AsyncMock()),
    ):
        client.put("/admin/threshold", json={"threshold": 0.77})

    assert abs(get_policy().base_threshold - 0.77) < 1e-6


def test_update_threshold_boundary_zero(client: TestClient) -> None:
    with (
        patch("app.api.admin._POLICY_AVAILABLE", True),
        patch("app.core.threshold_policy.ThresholdPolicy.persist_to_redis", new=AsyncMock()),
    ):
        resp = client.put("/admin/threshold", json={"threshold": 0.0})
    assert resp.status_code == 200
    assert resp.json()["current"] == pytest.approx(0.0)


def test_update_threshold_boundary_one(client: TestClient) -> None:
    with (
        patch("app.api.admin._POLICY_AVAILABLE", True),
        patch("app.core.threshold_policy.ThresholdPolicy.persist_to_redis", new=AsyncMock()),
    ):
        resp = client.put("/admin/threshold", json={"threshold": 1.0})
    assert resp.status_code == 200
    assert resp.json()["current"] == pytest.approx(1.0)


def test_update_threshold_rejects_above_one(client: TestClient) -> None:
    """Pydantic validation should reject threshold > 1.0 with 422."""
    resp = client.put("/admin/threshold", json={"threshold": 1.01})
    assert resp.status_code == 422


def test_update_threshold_rejects_below_zero(client: TestClient) -> None:
    """Pydantic validation should reject threshold < 0.0 with 422."""
    resp = client.put("/admin/threshold", json={"threshold": -0.01})
    assert resp.status_code == 422


def test_update_threshold_rejects_missing_field(client: TestClient) -> None:
    resp = client.put("/admin/threshold", json={})
    assert resp.status_code == 422


def test_update_threshold_returns_503_when_unavailable(client: TestClient) -> None:
    with patch("app.api.admin._POLICY_AVAILABLE", False):
        resp = client.put("/admin/threshold", json={"threshold": 0.85})
    assert resp.status_code == 503


def test_update_threshold_persists_to_redis(client: TestClient) -> None:
    """persist_to_redis() is called after a successful update."""
    mock_persist = AsyncMock()
    with (
        patch("app.api.admin._POLICY_AVAILABLE", True),
        patch("app.core.threshold_policy.ThresholdPolicy.persist_to_redis", mock_persist),
    ):
        resp = client.put("/admin/threshold", json={"threshold": 0.88})

    assert resp.status_code == 200
    mock_persist.assert_called_once()
