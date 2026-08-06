"""
Tests for Phase 6 authentication: admin route protection, OAuth callback,
session JWT validation, and key hashing.

Covers:
  - Admin routes return 401 without a session cookie
  - Admin routes return 401 with a tampered JWT
  - Admin routes return 401 with an expired JWT
  - A valid session cookie grants access to admin routes
  - Mocked OAuth callback issues a valid session cookie (no real Google call)
  - hash_api_key: deterministic, non-reversible, non-empty output

Injection strategy:
  - get_settings overridden via dependency_overrides for every test.
  - exchange_code_for_user_info patched at the app.api.auth module level to
    avoid any real network call to Google.
  - Admin cache functions patched as in test_admin.py.
  - No import from app.core or app.store.
"""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, patch

import jwt
import pytest
from fastapi.testclient import TestClient

from app.auth.google_oauth import _JWT_ALGORITHM, _SESSION_COOKIE_NAME, create_session_token
from app.auth.key_utils import hash_api_key
from app.config import ApiSettings, get_settings
from app.main import app

# ── Shared settings ──────────────────────────────────────────────────────

_SECRET = "test-session-secret-32-chars-long!!"

_TEST_SETTINGS = ApiSettings(
    groq_api_key="test-groq-key",
    redis_url="redis://localhost:6379",
    similarity_threshold_default=0.95,
    cache_ttl_default_seconds=86400,
    cache_ttl_short_seconds=3600,
    session_secret_key=_SECRET,
    session_ttl_seconds=3600,
)

_FAKE_USER_INFO = {
    "sub": "google-uid-123",
    "email": "admin@example.com",
    "name": "Test Admin",
}


@pytest.fixture(autouse=True)
def _override_settings():
    """Inject test settings for every test in this module."""
    app.dependency_overrides[get_settings] = lambda: _TEST_SETTINGS
    yield
    app.dependency_overrides.pop(get_settings, None)


@pytest.fixture()
def client() -> TestClient:
    """Return a TestClient with server exceptions surfaced."""
    return TestClient(app, raise_server_exceptions=True)


def _valid_session_cookie() -> str:
    """Mint a valid session JWT using the test secret."""
    return create_session_token(_FAKE_USER_INFO, _TEST_SETTINGS)


def _expired_session_cookie() -> str:
    """Mint an already-expired session JWT."""
    payload = {
        "sub": "google-uid-123",
        "email": "admin@example.com",
        "name": "Test Admin",
        "iat": int(time.time()) - 7200,
        "exp": int(time.time()) - 3600,   # expired 1 hour ago
    }
    return jwt.encode(payload, _SECRET, algorithm=_JWT_ALGORITHM)


def _tampered_session_cookie() -> str:
    """Mint a JWT signed with a different secret."""
    payload = {
        "sub": "attacker",
        "email": "attacker@evil.com",
        "name": "Attacker",
        "iat": int(time.time()),
        "exp": int(time.time()) + 3600,
    }
    return jwt.encode(payload, "wrong-secret", algorithm=_JWT_ALGORITHM)


# ── helpers to patch admin cache functions ───────────────────────────────

def _admin_cache_patches():
    """Return the three patches needed to make admin routes reach their logic."""
    return (
        patch("app.api.admin._CACHE_AVAILABLE", True),
        patch("app.api.admin._cache_invalidate", AsyncMock(return_value=None)),
        patch("app.api.admin._cache_threshold_test", AsyncMock()),
    )


# ── 401 without session cookie ───────────────────────────────────────────


def test_invalidate_without_cookie_returns_401(client: TestClient) -> None:
    """POST /admin/cache/invalidate must return 401 with no session cookie."""
    response = client.post(
        "/admin/cache/invalidate",
        json={"model": "llama3-8b-8192"},
        cookies={},
    )
    assert response.status_code == 401


def test_threshold_test_without_cookie_returns_401(client: TestClient) -> None:
    """POST /admin/cache/threshold-test must return 401 with no session cookie."""
    response = client.post(
        "/admin/cache/threshold-test",
        json={"prompt": "hello", "candidate_threshold": 0.9},
        cookies={},
    )
    assert response.status_code == 401


# ── 401 with tampered JWT ────────────────────────────────────────────────


def test_invalidate_with_tampered_jwt_returns_401(client: TestClient) -> None:
    """A JWT signed with the wrong secret must be rejected with 401."""
    response = client.post(
        "/admin/cache/invalidate",
        json={"model": "llama3-8b-8192"},
        cookies={_SESSION_COOKIE_NAME: _tampered_session_cookie()},
    )
    assert response.status_code == 401


def test_threshold_test_with_tampered_jwt_returns_401(client: TestClient) -> None:
    """A tampered JWT on the threshold-test route must return 401."""
    response = client.post(
        "/admin/cache/threshold-test",
        json={"prompt": "hello", "candidate_threshold": 0.9},
        cookies={_SESSION_COOKIE_NAME: _tampered_session_cookie()},
    )
    assert response.status_code == 401


# ── 401 with expired JWT ─────────────────────────────────────────────────


def test_invalidate_with_expired_jwt_returns_401(client: TestClient) -> None:
    """An expired session JWT must be rejected with 401."""
    response = client.post(
        "/admin/cache/invalidate",
        json={"model": "llama3-8b-8192"},
        cookies={_SESSION_COOKIE_NAME: _expired_session_cookie()},
    )
    assert response.status_code == 401


# ── 200 with valid session cookie ────────────────────────────────────────


def test_invalidate_with_valid_session_returns_200(client: TestClient) -> None:
    """A valid session cookie must grant access to the invalidate route."""
    p1, p2, p3 = _admin_cache_patches()
    with p1, p2, p3:
        response = client.post(
            "/admin/cache/invalidate",
            json={"model": "llama3-8b-8192"},
            cookies={_SESSION_COOKIE_NAME: _valid_session_cookie()},
        )
    assert response.status_code == 200
    assert response.json()["status"] == "invalidation_requested"


def test_threshold_test_with_valid_session_returns_200(client: TestClient) -> None:
    """A valid session cookie must grant access to the threshold-test route."""
    from types import SimpleNamespace
    fake_result = SimpleNamespace(
        would_hit=True,
        best_similarity_score=0.97,
        matched_prompt_preview="hello",
    )
    p1, p2, p3 = _admin_cache_patches()
    # Replace the generic threshold mock with one that returns our fake result.
    with p1, p2, patch("app.api.admin._cache_threshold_test", AsyncMock(return_value=fake_result)):
        response = client.post(
            "/admin/cache/threshold-test",
            json={"prompt": "hello", "candidate_threshold": 0.9},
            cookies={_SESSION_COOKIE_NAME: _valid_session_cookie()},
        )
    assert response.status_code == 200
    assert response.json()["would_hit"] is True


# ── OAuth callback issues a valid session cookie ─────────────────────────


def test_callback_sets_session_cookie_on_success(client: TestClient) -> None:
    """A mocked successful OAuth callback must set the dejavu_session cookie."""
    with patch(
        "app.api.auth.exchange_code_for_user_info",
        new=AsyncMock(return_value=_FAKE_USER_INFO),
    ):
        # TestClient follows redirects by default; disable to inspect the
        # 307 response and its Set-Cookie header directly.
        response = client.get(
            "/auth/callback",
            params={"code": "fake-code", "state": "fake-state"},
            follow_redirects=False,
        )

    # Callback redirects to /docs on success.
    assert response.status_code in (302, 303, 307, 308)
    assert _SESSION_COOKIE_NAME in response.cookies


def test_callback_cookie_contains_valid_jwt(client: TestClient) -> None:
    """The session cookie set by the callback must contain a verifiable JWT."""
    with patch(
        "app.api.auth.exchange_code_for_user_info",
        new=AsyncMock(return_value=_FAKE_USER_INFO),
    ):
        response = client.get(
            "/auth/callback",
            params={"code": "fake-code", "state": "fake-state"},
            follow_redirects=False,
        )

    token = response.cookies[_SESSION_COOKIE_NAME]
    claims = jwt.decode(token, _SECRET, algorithms=[_JWT_ALGORITHM])
    assert claims["email"] == _FAKE_USER_INFO["email"]
    assert claims["sub"] == _FAKE_USER_INFO["sub"]
    assert "exp" in claims


# ── hash_api_key ─────────────────────────────────────────────────────────


def test_hash_api_key_returns_nonempty_hex_string() -> None:
    """hash_api_key must return a non-empty hex string."""
    result = hash_api_key("gsk_test_key_12345")
    assert isinstance(result, str)
    assert len(result) > 0
    # SHA-256 hex digest is always 64 characters.
    assert len(result) == 64
    assert all(c in "0123456789abcdef" for c in result)


def test_hash_api_key_is_deterministic() -> None:
    """hash_api_key must return the same digest for the same input."""
    key = "gsk_test_key_12345"
    assert hash_api_key(key) == hash_api_key(key)


def test_hash_api_key_different_inputs_produce_different_digests() -> None:
    """Distinct keys must produce distinct digests."""
    assert hash_api_key("key-one") != hash_api_key("key-two")


def test_hash_api_key_does_not_contain_raw_key() -> None:
    """The digest must not contain the plaintext key value."""
    key = "gsk_plaintext_secret"
    digest = hash_api_key(key)
    assert key not in digest
