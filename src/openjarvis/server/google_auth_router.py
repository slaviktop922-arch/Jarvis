"""Google sign-in routes for the account-isolated web application."""

from __future__ import annotations

import hmac
import logging
import os
import secrets
import threading
import time
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse

from openjarvis.server.auth_sessions import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    google_auth_enabled,
    issue_session,
    verify_session,
)

logger = logging.getLogger(__name__)
_STATE_COOKIE = "openjarvis_google_oauth_state"
_GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
_STATE_MAX_AGE = 600
_MOBILE_HANDOFF_MAX_AGE = 120
_MOBILE_HANDOFF_LIMIT = 256
_mobile_handoffs: dict[str, tuple[str, float]] = {}
_mobile_handoffs_lock = threading.Lock()


def _secure_cookie(request: Request) -> bool:
    return (
        request.url.scheme == "https" or os.environ.get("RENDER", "").lower() == "true"
    )


def _verify_google_id_token(token: str, client_id: str) -> dict[str, object]:
    try:
        from google.auth.exceptions import GoogleAuthError
        from google.auth.transport.requests import Request as GoogleRequest
        from google.oauth2 import id_token
        from requests.exceptions import RequestException
    except ImportError as exc:
        raise HTTPException(
            status_code=503,
            detail="Google sign-in dependencies are unavailable on this server",
        ) from exc

    try:
        claims = id_token.verify_oauth2_token(token, GoogleRequest(), client_id)
    except (GoogleAuthError, RequestException, ValueError) as exc:
        logger.info("Google ID token verification failed: %s", exc)
        raise HTTPException(status_code=401, detail="Invalid Google sign-in") from exc

    if (
        claims.get("iss") not in {"accounts.google.com", "https://accounts.google.com"}
        or claims.get("email_verified") is not True
        or not isinstance(claims.get("sub"), str)
        or not claims["sub"]
        or not isinstance(claims.get("email"), str)
        or not claims["email"]
    ):
        raise HTTPException(status_code=401, detail="Google account is not verified")
    return claims


def _issue_mobile_handoff(session_token: str) -> str:
    now = time.monotonic()
    with _mobile_handoffs_lock:
        expired = [
            code
            for code, (_, expires_at) in _mobile_handoffs.items()
            if expires_at <= now
        ]
        for code in expired:
            del _mobile_handoffs[code]
        while len(_mobile_handoffs) >= _MOBILE_HANDOFF_LIMIT:
            _mobile_handoffs.pop(next(iter(_mobile_handoffs)))
        code = secrets.token_urlsafe(32)
        _mobile_handoffs[code] = (session_token, now + _MOBILE_HANDOFF_MAX_AGE)
        return code


def _consume_mobile_handoff(code: str) -> str | None:
    with _mobile_handoffs_lock:
        handoff = _mobile_handoffs.pop(code, None)
    if handoff is None or handoff[1] <= time.monotonic():
        return None
    return handoff[0]


def create_google_auth_router(api_key: str) -> APIRouter:
    """Create auth endpoints, disabled until multi-user isolation is enabled."""
    router = APIRouter(prefix="/api/auth", tags=["authentication"])

    @router.get("/session")
    async def session(request: Request) -> dict[str, object]:
        enabled = google_auth_enabled(api_key)
        identity = (
            verify_session(request.cookies.get(SESSION_COOKIE), api_key)
            if enabled
            else None
        )
        payload = {
            "enabled": enabled,
            "authenticated": identity is not None,
            "email": identity["email"] if identity else None,
            "subject": identity["sub"] if identity else None,
        }
        return JSONResponse(
            payload,
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate",
                "Pragma": "no-cache",
                "Vary": "Cookie",
            },
        )

    @router.get("/google/start")
    async def google_start(request: Request, client: str = "") -> Response:
        if not google_auth_enabled(api_key):
            raise HTTPException(status_code=404, detail="Google sign-in is not enabled")

        state = secrets.token_urlsafe(32)
        if client == "android":
            state = f"{state}.android"
        query = urlencode(
            {
                "client_id": os.environ["GOOGLE_CLIENT_ID"],
                "redirect_uri": os.environ["GOOGLE_REDIRECT_URI"],
                "response_type": "code",
                "scope": "openid email profile",
                "state": state,
                "prompt": "select_account",
            }
        )
        response = RedirectResponse(f"{_GOOGLE_AUTH_URL}?{query}", status_code=302)
        response.set_cookie(
            _STATE_COOKIE,
            state,
            max_age=_STATE_MAX_AGE,
            httponly=True,
            secure=_secure_cookie(request),
            samesite="lax",
            path="/api/auth/google",
        )
        return response

    @router.post("/google/mobile-exchange")
    async def google_mobile_exchange(request: Request) -> Response:
        if not google_auth_enabled(api_key):
            raise HTTPException(status_code=404, detail="Google sign-in is not enabled")
        if request.headers.get("origin") != "https://appassets.androidplatform.net":
            raise HTTPException(status_code=403, detail="Android app origin required")
        try:
            body = await request.json()
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail="Invalid handoff request",
            ) from exc
        code = body.get("code") if isinstance(body, dict) else None
        if not isinstance(code, str) or not code or len(code) > 128:
            raise HTTPException(status_code=400, detail="Invalid handoff code")
        session_token = _consume_mobile_handoff(code)
        identity = verify_session(session_token, api_key)
        if identity is None:
            raise HTTPException(
                status_code=401,
                detail="Google sign-in handoff expired",
            )

        response = JSONResponse({"authenticated": True})
        response.set_cookie(
            SESSION_COOKIE,
            session_token,
            max_age=SESSION_MAX_AGE,
            httponly=True,
            secure=_secure_cookie(request),
            samesite="none",
            path="/",
        )
        return response

    @router.get("/google/callback")
    async def google_callback(
        request: Request,
        code: str = "",
        state: str = "",
        error: str = "",
    ) -> Response:
        if not google_auth_enabled(api_key):
            raise HTTPException(status_code=404, detail="Google sign-in is not enabled")
        if error or not code:
            raise HTTPException(
                status_code=401, detail="Google sign-in was not completed"
            )
        expected_state = request.cookies.get(_STATE_COOKIE, "")
        if not expected_state or not hmac.compare_digest(state, expected_state):
            raise HTTPException(status_code=400, detail="Invalid Google sign-in state")

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                token_response = await client.post(
                    _GOOGLE_TOKEN_URL,
                    data={
                        "client_id": os.environ["GOOGLE_CLIENT_ID"],
                        "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
                        "code": code,
                        "grant_type": "authorization_code",
                        "redirect_uri": os.environ["GOOGLE_REDIRECT_URI"],
                    },
                )
                token_response.raise_for_status()
                token_body = token_response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Google OAuth code exchange failed: %s", exc)
            raise HTTPException(
                status_code=502,
                detail="Google sign-in could not be completed",
            ) from exc

        google_token = (
            token_body.get("id_token") if isinstance(token_body, dict) else None
        )
        if not isinstance(google_token, str) or not google_token:
            raise HTTPException(
                status_code=502, detail="Google did not return an ID token"
            )
        identity = _verify_google_id_token(
            google_token,
            os.environ["GOOGLE_CLIENT_ID"],
        )
        session_token = issue_session(
            str(identity["sub"]),
            str(identity["email"]),
            api_key,
        )
        if state.endswith(".android"):
            handoff_code = _issue_mobile_handoff(session_token)
            response = RedirectResponse(
                f"jarviz://auth?code={handoff_code}",
                status_code=303,
            )
        else:
            response = RedirectResponse("/", status_code=303)
            response.set_cookie(
                SESSION_COOKIE,
                session_token,
                max_age=SESSION_MAX_AGE,
                httponly=True,
                secure=_secure_cookie(request),
                samesite="lax",
                path="/",
            )
        response.delete_cookie(
            _STATE_COOKIE,
            path="/api/auth/google",
            secure=_secure_cookie(request),
            httponly=True,
            samesite="lax",
        )
        return response

    @router.post("/logout")
    async def logout(request: Request) -> Response:
        response = Response(status_code=204)
        # The Android app is cross-origin: a Lax cookie header would be ignored.
        android = (
            request.headers.get("origin") == "https://appassets.androidplatform.net"
        )
        response.delete_cookie(
            SESSION_COOKIE,
            path="/",
            secure=android or _secure_cookie(request),
            httponly=True,
            samesite="none" if android else "lax",
        )
        return response

    return router
