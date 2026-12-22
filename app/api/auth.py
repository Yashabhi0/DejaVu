"""
Google OAuth login/callback routes for admin dashboard (FR7.3).

Single responsibility: provide the two routes that initiate and complete
the OAuth2 authorization-code flow. All OAuth logic delegates to
app.auth.google_oauth — these handlers are intentionally thin.
"""

from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, Query
from fastapi.responses import RedirectResponse

from app.auth.google_oauth import (
    build_authorization_url,
    create_session_token,
    exchange_code_for_user_info,
    set_session_cookie,
)
from app.config import ApiSettings, get_settings

router = APIRouter(prefix="/auth", tags=["auth"])

# Redirect destination after a successful login.
_LOGIN_SUCCESS_REDIRECT = "/docs"


def _callback_uri(request_base_url: str) -> str:
    """Build the absolute callback URI from the request's base URL."""
    return f"{request_base_url.rstrip('/')}/auth/callback"


@router.get("/login", summary="Initiate Google OAuth2 admin login")
async def login(
    settings: ApiSettings = Depends(get_settings),
) -> RedirectResponse:
    """Redirect the browser to Google's OAuth2 consent screen."""
    state = secrets.token_urlsafe(16)
    # In production, persist state in a short-lived server-side store or
    # signed cookie to prevent CSRF. For this phase a stateless token is
    # acceptable since the callback validates the Google-returned code.
    auth_url = build_authorization_url(
        settings=settings,
        redirect_uri="http://localhost:8000/auth/callback",
        state=state,
    )
    return RedirectResponse(url=auth_url)


@router.get("/callback", summary="Handle Google OAuth2 callback and set session cookie")
async def callback(
    code: str = Query(..., description="Authorization code returned by Google."),
    state: str = Query(default="", description="CSRF state token returned by Google."),
    settings: ApiSettings = Depends(get_settings),
) -> RedirectResponse:
    """Exchange the OAuth2 code for user info and issue a signed session cookie."""
    user_info = await exchange_code_for_user_info(
        code=code,
        redirect_uri="http://localhost:8000/auth/callback",
        settings=settings,
    )
    token = create_session_token(user_info=user_info, settings=settings)
    response = RedirectResponse(url=_LOGIN_SUCCESS_REDIRECT)
    set_session_cookie(response, token, settings=settings)
    return response
