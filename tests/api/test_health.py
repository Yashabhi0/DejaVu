"""
Tests for GET /health.

Scope: confirms the liveness endpoint returns HTTP 200 with a valid
JSON body containing {"status": "ok"}. No mocking of app.core or
app.store — this phase has zero dependency on either.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client() -> TestClient:
    """Return a TestClient bound to the FastAPI app."""
    return TestClient(app)


def test_health_returns_200(client: TestClient) -> None:
    """GET /health must respond with HTTP 200."""
    response = client.get("/health")
    assert response.status_code == 200


def test_health_returns_json(client: TestClient) -> None:
    """GET /health body must be valid JSON."""
    response = client.get("/health")
    # .json() raises if the body is not valid JSON
    body = response.json()
    assert isinstance(body, dict)


def test_health_status_is_ok(client: TestClient) -> None:
    """GET /health JSON body must contain {"status": "ok"}."""
    response = client.get("/health")
    body = response.json()
    assert "status" in body
    assert body["status"] == "ok"
