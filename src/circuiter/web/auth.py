"""Authentication helpers for Circuiter Studio & hosted /mcp (sessions + API keys)."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import HTTPException, Request

from circuiter.db.store import LOCAL_USER_ID, DatabaseStore

SESSION_COOKIE_NAME = "circuiter_session"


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
        raise HTTPException(status_code=401, detail="Authentication required. Sign in or pass an API key.")

    return {
        "id": LOCAL_USER_ID,
        "email": "local@circuiter.local",
        "display_name": "Local Workspace",
        "created_at": "",
        "authenticated": False,
    }
