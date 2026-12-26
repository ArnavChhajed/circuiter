"""Authentication helpers for Circuiter Studio & hosted /mcp (Google OAuth, sessions, API keys)."""

from __future__ import annotations

import os
import urllib.parse
from typing import Any, Optional

import httpx
from fastapi import HTTPException, Request

from circuiter.db.store import LOCAL_USER_ID, DatabaseStore

SESSION_COOKIE_NAME = "circuiter_session"
GOOGLE_OAUTH_STATE_COOKIE = "circuiter_oauth_state"

_GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
_GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
_GOOGLE_USERINFO_ENDPOINT = "https://openidconnect.googleapis.com/v1/userinfo"


def get_google_oauth_config(request: Optional[Request] = None) -> dict[str, Any]:
    """Return Google OAuth 2.0 client config from environment variables."""
    client_id = (os.environ.get("GOOGLE_CLIENT_ID") or "").strip()
    client_secret = (os.environ.get("GOOGLE_CLIENT_SECRET") or "").strip()
    redirect_uri = (os.environ.get("GOOGLE_REDIRECT_URI") or "").strip()
    if not redirect_uri and request is not None:
        base = str(request.base_url).rstrip("/")
        # Honor reverse-proxy HTTPS scheme when hosted behind Fly/Render/Railway/Nginx
        fwd_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        if fwd_proto == "https" and base.startswith("http://"):
            base = "https://" + base[len("http://"):]
        redirect_uri = f"{base}/api/auth/google/callback"
    return {
        "enabled": bool(client_id and client_secret),
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
    }


def build_google_auth_url(*, client_id: str, redirect_uri: str, state: str) -> str:
    """Build the Google OAuth 2.0 authorization URL with CSRF state protection."""
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "access_type": "online",
        "prompt": "select_account",
    }
    return f"{_GOOGLE_AUTH_ENDPOINT}?{urllib.parse.urlencode(params)}"


def exchange_google_code(
    *,
    code: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
) -> dict[str, Any]:
    """Exchange an authorization code with Google and return verified user profile fields."""
    with httpx.Client(timeout=15.0) as client:
        tok_resp = client.post(
            _GOOGLE_TOKEN_ENDPOINT,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        if tok_resp.status_code != 200:
            raise HTTPException(status_code=401, detail="Google OAuth token exchange failed.")
        access_token = tok_resp.json().get("access_token")
        if not access_token:
            raise HTTPException(status_code=401, detail="Google OAuth did not return an access token.")

        info_resp = client.get(
            _GOOGLE_USERINFO_ENDPOINT,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if info_resp.status_code != 200:
            raise HTTPException(status_code=401, detail="Could not fetch Google user profile.")
        info = info_resp.json()

    if not info.get("email") or not info.get("sub"):
        raise HTTPException(status_code=401, detail="Google profile did not include a verified email.")
    if info.get("email_verified") is False:
        raise HTTPException(status_code=401, detail="Google email address must be verified.")

    return {
        "google_sub": str(info["sub"]),
        "email": str(info["email"]).strip().lower(),
        "display_name": str(info.get("name") or info["email"].split("@", 1)[0]),
        "avatar_url": str(info.get("picture") or "") or None,
    }


def extract_auth_token(request: Request) -> tuple[Optional[str], Optional[str]]:
    """Return `(token, source)` from Authorization header, X-API-Key header, or session cookie."""
    auth_header = request.headers.get("authorization") or ""
    if auth_header.lower().startswith("bearer "):
        tok = auth_header[7:].strip()
        if tok:
            return tok, "bearer"
    api_key = (request.headers.get("x-api-key") or "").strip()
    if api_key:
        return api_key, "x-api-key"
    cookie_tok = (request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
    if cookie_tok:
        return cookie_tok, "cookie"
    return None, None


def resolve_request_user(
    request: Request,
    db: DatabaseStore,
    *,
    require_auth: bool = False,
) -> dict[str, Any]:
    """Resolve the current user from session/API key, or fall back to local workspace user."""
    token, _source = extract_auth_token(request)
    if token:
        user: Optional[dict[str, Any]] = None
        if token.startswith("circ_"):
            user = db.get_user_by_api_key(token)
        elif token.startswith("ses_"):
            user = db.get_user_by_session(token)
        else:
            # Support either prefixless lookup if a client passes a key or session
            user = db.get_user_by_api_key(token) or db.get_user_by_session(token)
        if user is None:
            raise HTTPException(status_code=401, detail="Invalid or expired credentials.")
        return {**user, "authenticated": True}

    if require_auth:
        raise HTTPException(status_code=401, detail="Authentication required. Sign in with Google or email.")

    return {
        "id": LOCAL_USER_ID,
        "email": "local@circuiter.local",
        "display_name": "Local Workspace",
        "created_at": "",
        "auth_provider": "local",
        "avatar_url": None,
        "is_admin": False,
        "self_improve_opt_in": False,
        "authenticated": False,
    }
