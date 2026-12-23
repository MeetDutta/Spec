"""CSRF protection for all state-changing requests (session-bound + double-submit)."""
from __future__ import annotations

import hmac
import secrets
from typing import Optional

from fastapi import HTTPException, Request

CSRF_COOKIE_NAME = "specguard_csrf_anon"
CSRF_HEADER_NAME = "x-csrf-token"
CSRF_FORM_FIELD = "csrf_token"
STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def ensure_anon_csrf_token(request: Request) -> str:
    """Return a double-submit CSRF token for unauthenticated forms (login/setup)."""
    existing = request.cookies.get(CSRF_COOKIE_NAME, "").strip()
    if existing and len(existing) >= 32:
        return existing
    return secrets.token_urlsafe(32)


def get_csrf_token(request: Request) -> str:
    """Return the active CSRF token (session-bound if logged in, else pre-auth token)."""
    session = getattr(request.state, "session", None)
    if session and session.get("csrf_token"):
        return str(session["csrf_token"])
    cached = getattr(request.state, "anon_csrf_token", None)
    if cached:
        return str(cached)
    token = ensure_anon_csrf_token(request)
    request.state.anon_csrf_token = token
    return token


def set_anon_csrf_cookie(response, token: str, secure: bool = False, samesite: str = "lax") -> None:
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=token,
        path="/",
        httponly=True,
        samesite=samesite,
        secure=secure,
    )


async def validate_csrf(request: Request, form_token: Optional[str] = None) -> None:
    """Verify CSRF token in constant time for state-changing HTTP requests."""
    if request.method.upper() not in STATE_CHANGING_METHODS:
        return

    supplied = (request.headers.get(CSRF_HEADER_NAME) or "").strip()
    if not supplied and form_token is not None:
        supplied = form_token.strip()
    if not supplied:
        content_type = (request.headers.get("content-type") or "").lower()
        if "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
            form = await request.form()
            raw = form.get(CSRF_FORM_FIELD)
            supplied = str(raw).strip() if raw is not None else ""

    session = getattr(request.state, "session", None)
    if session and session.get("csrf_token"):
        expected = str(session["csrf_token"])
    else:
        expected = request.cookies.get(CSRF_COOKIE_NAME, "").strip()

    if not expected or not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=403, detail="Invalid or missing CSRF token.")
