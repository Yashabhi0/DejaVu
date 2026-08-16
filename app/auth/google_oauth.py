"""
Google OAuth admin dashboard authentication (FR7.3).

Single responsibility: implement the authorization-code flow against Google
using authlib, issue and validate short-lived signed session JWTs, and expose
the require_admin_session FastAPI dependency that protects admin routes.

Flow:
  1. GET /auth/login  → redirect to Google consent screen
  2. GET /auth/callback → exchange code, verify user, set httpOnly JWT cookie
  3. Every admin route → require_admin_session reads and validates the cookie

Session storage: stateless signed JWT in an httpOnly, SameSite=Lax cookie.
No server-side session table is needed at this scale.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import jwt
from authlib.integrations.httpx_client import AsyncOAuth2Client
from fastapi import Cookie, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from app.config import ApiSettings, get_settings

logger = logging.getLogger(__name__)

# ── Google OAuth endpoints ──────────────────────────────────────────────
_GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
_GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"

_JWT_ALGORITHM = "HS256"
_SESSION_COOKIE_NAME = "dejavu_session"


# ── OAuth helpers ───────────────────────────────────────────────────────


def build_authorization_url(
    settings: ApiSettings,
    redirect_uri: str,
    state: str,
) -> str:
    """Return the Google OAuth2 authorization URL for the admin login flow."""
    client = AsyncOAuth2Client(
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret.get_secret_value(),
        redirect_uri=redirect_uri,
        scope="openid email profile",
    )
    url, _ = client.create_authorization_url(
        _GOOGLE_AUTHORIZE_URL,
        state=state,
    )
    return url


async def exchange_code_for_user_info(
    code: str,
    redirect_uri: str,
    settings: ApiSettings,
) -> dict[str, Any]:
    """Exchange an OAuth2 authorization code for verified Google user info.

    Returns a dict with at minimum: sub, email, name.
    Raises HTTPException(502) if the token exchange or userinfo fetch fails.
    """
    async with AsyncOAuth2Client(
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret.get_secret_value(),
        redirect_uri=redirect_uri,
    ) as client:
        try:
            token = await client.fetch_token(
                _GOOGLE_TOKEN_URL,
                code=code,
            )
        except Exception as exc:
            # Never log the code or token values.
            logger.error("Token exchange failed: %s", type(exc).__name__)
            raise HTTPException(status_code=502, detail="OAuth token exchange failed.") from exc

        try:
            resp = await client.get(_GOOGLE_USERINFO_URL)
            resp.raise_for_status()
            user_info: dict[str, Any] = resp.json()
        except Exception as exc:
            logger.error("Userinfo fetch failed: %s", type(exc).__name__)
            raise HTTPException(status_code=502, detail="Failed to retrieve user info.") from exc

    logger.info("OAuth login successful for sub=%s", user_info.get("sub", "unknown"))
    return user_info


# ── JWT session helpers ─────────────────────────────────────────────────


def create_session_token(user_info: dict[str, Any], settings: ApiSettings) -> str:
    """Create a signed JWT encoding the admin session claims."""
    now = int(time.time())
    payload = {
        "sub": user_info.get("sub", ""),
        "email": user_info.get("email", ""),
        "name": user_info.get("name", ""),
        "iat": now,
        "exp": now + settings.session_ttl_seconds,
    }
    return jwt.encode(
        payload,
        settings.session_secret_key.get_secret_value(),
        algorithm=_JWT_ALGORITHM,
    )


def decode_session_token(token: str, settings: ApiSettings) -> dict[str, Any]:
    """Decode and verify a session JWT; raises jwt.PyJWTError on any failure."""
    return jwt.decode(
        token,
        settings.session_secret_key.get_secret_value(),
        algorithms=[_JWT_ALGORITHM],
    )


def set_session_cookie(
    response: RedirectResponse,
    token: str,
    settings: ApiSettings | None = None,
) -> None:
    """Attach the session JWT as an httpOnly, SameSite=Lax cookie to a response."""
    is_secure = False
    max_age = 3600
    if settings is not None:
        is_secure = settings.secure_cookie or (settings.app_env.lower() == "production")
        max_age = settings.session_ttl_seconds

    response.set_cookie(
        key=_SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=is_secure,
        max_age=max_age,
    )


# ── Admin session dependency ────────────────────────────────────────────


def require_admin_session(
    dejavu_session: str | None = Cookie(default=None, alias=_SESSION_COOKIE_NAME),
    settings: ApiSettings = Depends(get_settings),
) -> dict[str, Any]:
    """FastAPI dependency that validates the admin session cookie.

    Returns the decoded JWT claims on success.
    Raises HTTPException(401) if the cookie is absent, expired, or tampered.
    This is the single canonical auth check — all admin routes depend on it.
    """
    if dejavu_session is None:
        raise HTTPException(status_code=401, detail="Admin session required.")

    try:
        claims = decode_session_token(dejavu_session, settings)
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Session expired. Please log in again.")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid session token.")

    logger.info("Admin request authenticated for email=%s", claims.get("email", "unknown"))
    return claims
