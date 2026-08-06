"""
Tests for admin cache-management endpoints.

Covers:
  - POST /admin/cache/invalidate: valid request succeeds (200)
  - POST /admin/cache/invalidate: all fields None returns 422
  - POST /admin/cache/invalidate: single field provided succeeds
  - POST /admin/cache/threshold-test: valid request succeeds (200)
  - POST /admin/cache/threshold-test: missing required fields returns 422

Injection strategy:
  - _cache_invalidate and _cache_threshold_test are patched at the
    app.api.admin module level (unittest.mock.patch) because they are
    plain module-level names, not FastAPI dependencies.
  - _CACHE_AVAILABLE is also patched to True so the 503 guard does not
    trigger — tests exercise route + model logic, not availability checks.
  - Every request carries a valid admin session cookie (Phase 6 added auth).
    The cookie is minted directly via create_session_token() using the test
    secret — no real Google OAuth call is made.
  - No import from app.core or app.store.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.auth.google_oauth import _SESSION_COOKIE_NAME, create_session_token
from app.config import ApiSettings, get_settings
from app.main import app

# ── Shared settings override ────────────────────────────────────────────

_SECRET = "test-session-secret-32-chars-long!!"

_TEST_SETTINGS = ApiSettings(
    groq_api_key="test-key",
    redis_url="redis://localhost:6379",
    similarity_threshold_default=0.95,
    cache_ttl_default_seconds=86400,
    cache_ttl_short_seconds=3600,
    session_secret_key=_SECRET,
    session_ttl_seconds=3600,
)

_FAKE_USER = {"sub": "uid-test", "email": "admin@test.com", "name": "Test"}


def _session_cookie() -> dict[str, str]:
    """Return a cookies dict with a valid admin session JWT."""
    token = create_session_token(_FAKE_USER, _TEST_SETTINGS)
    return {_SESSION_COOKIE_NAME: token}


@pytest.fixture(autouse=True)
def _override_settings():
    """Inject test settings for every test in this module."""
    app.dependency_overrides[get_settings] = lambda: _TEST_SETTINGS
    yield
    app.dependency_overrides.pop(get_settings, None)


@pytest.fixture()
def client() -> TestClient:
    """Return a TestClient with server exceptions surfaced as test failures."""
    return TestClient(app, raise_server_exceptions=True)


# ── Helpers ─────────────────────────────────────────────────────────────

# Context-manager stack that makes both admin cache functions available
# and the availability flag True for the duration of a test.
def _cache_available(mock_invalidate: AsyncMock, mock_threshold: AsyncMock):
    """Return a combined patch context that enables the cache service stubs."""
    return (
        patch("app.api.admin._CACHE_AVAILABLE", True),
        patch("app.api.admin._cache_invalidate", mock_invalidate),
        patch("app.api.admin._cache_threshold_test", mock_threshold),
    )


# ── POST /admin/cache/invalidate ─────────────────────────────────────────


def test_invalidate_with_model_field_returns_200(client: TestClient) -> None:
    """A valid invalidate request targeting model only must return 200 and echo criteria."""
    mock_inv = AsyncMock(return_value=None)
    mock_thr = AsyncMock()

    p1, p2, p3 = _cache_available(mock_inv, mock_thr)
    with p1, p2, p3:
        response = client.post(
            "/admin/cache/invalidate",
            json={"model": "llama3-8b-8192"},
            cookies=_session_cookie(),
        )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "invalidation_requested"
    assert body["criteria"]["model"] == "llama3-8b-8192"
    assert body["criteria"]["prefix"] is None
    assert body["criteria"]["tag"] is None
    assert body["criteria"]["system_prompt_hash"] is None
    mock_inv.assert_called_once_with(
        prefix=None,
        tag=None,
        model="llama3-8b-8192",
        system_prompt_hash=None,
    )


def test_invalidate_with_prefix_returns_200(client: TestClient) -> None:
    """A valid invalidate request targeting prefix only must return 200."""
    mock_inv = AsyncMock(return_value=None)
    mock_thr = AsyncMock()

    p1, p2, p3 = _cache_available(mock_inv, mock_thr)
    with p1, p2, p3:
        response = client.post(
            "/admin/cache/invalidate",
            json={"prefix": "user:42:"},
            cookies=_session_cookie(),
        )

    assert response.status_code == 200
    assert response.json()["criteria"]["prefix"] == "user:42:"
    mock_inv.assert_called_once()


def test_invalidate_with_tag_and_system_prompt_hash_returns_200(client: TestClient) -> None:
    """Multiple targeting fields may be combined in one request."""
    mock_inv = AsyncMock(return_value=None)
    mock_thr = AsyncMock()

    p1, p2, p3 = _cache_available(mock_inv, mock_thr)
    with p1, p2, p3:
        response = client.post(
            "/admin/cache/invalidate",
            json={"tag": "weather", "system_prompt_hash": "abc123"},
            cookies=_session_cookie(),
        )

    assert response.status_code == 200
    body = response.json()
    assert body["criteria"]["tag"] == "weather"
    assert body["criteria"]["system_prompt_hash"] == "abc123"


def test_invalidate_all_fields_none_returns_422(client: TestClient) -> None:
    """Sending an empty object must be rejected by the model validator with 422."""
    response = client.post(
        "/admin/cache/invalidate",
        json={},
        cookies=_session_cookie(),
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    # Pydantic surfaces the ValueError message somewhere in the detail list.
    assert any(
        "at least one" in str(item).lower() for item in detail
    )


def test_invalidate_explicit_null_fields_returns_422(client: TestClient) -> None:
    """Explicit null values for all fields must also be rejected."""
    response = client.post(
        "/admin/cache/invalidate",
        json={"prefix": None, "tag": None, "model": None, "system_prompt_hash": None},
        cookies=_session_cookie(),
    )
    assert response.status_code == 422


def test_invalidate_unknown_field_returns_422(client: TestClient) -> None:
    """extra='forbid' means unknown fields must produce 422."""
    mock_inv = AsyncMock(return_value=None)
    mock_thr = AsyncMock()

    p1, p2, p3 = _cache_available(mock_inv, mock_thr)
    with p1, p2, p3:
        response = client.post(
            "/admin/cache/invalidate",
            json={"model": "llama3-8b-8192", "unknown_field": "oops"},
            cookies=_session_cookie(),
        )

    assert response.status_code == 422


# ── POST /admin/cache/threshold-test ────────────────────────────────────


def test_threshold_test_valid_request_returns_200(client: TestClient) -> None:
    """A valid threshold-test request must return 200 with the mocked result."""
    fake_result = SimpleNamespace(
        would_hit=True,
        best_similarity_score=0.97,
        matched_prompt_preview="What is the capital of France?",
    )
    mock_inv = AsyncMock(return_value=None)
    mock_thr = AsyncMock(return_value=fake_result)

    p1, p2, p3 = _cache_available(mock_inv, mock_thr)
    with p1, p2, p3:
        response = client.post(
            "/admin/cache/threshold-test",
            json={"prompt": "What is the capital of France?", "candidate_threshold": 0.95},
            cookies=_session_cookie(),
        )

    assert response.status_code == 200
    body = response.json()
    assert body["would_hit"] is True
    assert abs(body["best_similarity_score"] - 0.97) < 1e-6
    assert body["matched_prompt_preview"] == "What is the capital of France?"
    mock_thr.assert_called_once_with(
        prompt="What is the capital of France?",
        candidate_threshold=0.95,
        model=None,
    )


def test_threshold_test_with_model_filter(client: TestClient) -> None:
    """Optional model field must be forwarded to the threshold_test call."""
    fake_result = SimpleNamespace(
        would_hit=False,
        best_similarity_score=0.72,
        matched_prompt_preview=None,
    )
    mock_inv = AsyncMock(return_value=None)
    mock_thr = AsyncMock(return_value=fake_result)

    p1, p2, p3 = _cache_available(mock_inv, mock_thr)
    with p1, p2, p3:
        response = client.post(
            "/admin/cache/threshold-test",
            json={
                "prompt": "Explain recursion",
                "candidate_threshold": 0.90,
                "model": "llama3-8b-8192",
            },
            cookies=_session_cookie(),
        )

    assert response.status_code == 200
    body = response.json()
    assert body["would_hit"] is False
    mock_thr.assert_called_once_with(
        prompt="Explain recursion",
        candidate_threshold=0.90,
        model="llama3-8b-8192",
    )


def test_threshold_test_missing_prompt_returns_422(client: TestClient) -> None:
    """Omitting the required prompt field must return 422."""
    response = client.post(
        "/admin/cache/threshold-test",
        json={"candidate_threshold": 0.95},
        cookies=_session_cookie(),
    )
    assert response.status_code == 422


def test_threshold_test_missing_threshold_returns_422(client: TestClient) -> None:
    """Omitting the required candidate_threshold field must return 422."""
    response = client.post(
        "/admin/cache/threshold-test",
        json={"prompt": "hello"},
        cookies=_session_cookie(),
    )
    assert response.status_code == 422


def test_threshold_test_threshold_out_of_range_returns_422(client: TestClient) -> None:
    """candidate_threshold above 1.0 must be rejected by Pydantic validation."""
    response = client.post(
        "/admin/cache/threshold-test",
        json={"prompt": "hello", "candidate_threshold": 1.5},
        cookies=_session_cookie(),
    )
    assert response.status_code == 422


# ── Cache unavailable (503) ──────────────────────────────────────────────


def test_invalidate_returns_503_when_cache_unavailable(client: TestClient) -> None:
    """When _CACHE_AVAILABLE is False, both routes must return 503."""
    with patch("app.api.admin._CACHE_AVAILABLE", False):
        response = client.post(
            "/admin/cache/invalidate",
            json={"model": "llama3-8b-8192"},
            cookies=_session_cookie(),
        )
    assert response.status_code == 503


def test_threshold_test_returns_503_when_cache_unavailable(client: TestClient) -> None:
    """When _CACHE_AVAILABLE is False, threshold-test must return 503."""
    with patch("app.api.admin._CACHE_AVAILABLE", False):
        response = client.post(
            "/admin/cache/threshold-test",
            json={"prompt": "hello", "candidate_threshold": 0.9},
            cookies=_session_cookie(),
        )
    assert response.status_code == 503
