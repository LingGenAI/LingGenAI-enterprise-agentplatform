"""Shared bearer-token helpers for control-plane HTTP routers."""

from __future__ import annotations

from fastapi import HTTPException

from .sessions import verify_session
from .user_keys import verify_user_key


def bearer_token(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(status_code=401, detail="missing bearer token")
    return token


def authenticated_user(conn, authorization: str | None) -> tuple:
    """Resolve the user's row (id, user_id, expires_at, idp, status, org_id, username).

    Two credential kinds reach here: a browser session, and (W25) a
    self-service ``usr_`` API key — the key answers the same row shape with
    ``idp='api_key'`` and carries the user's current roles, so every
    endpoint accepts both without per-route changes.
    """

    token = bearer_token(authorization)
    row = verify_session(conn, token)
    if row is None and token.startswith("usr_"):
        row = verify_user_key(conn, token)
    if row is None:
        raise HTTPException(status_code=401, detail="unknown or expired session")
    return row


__all__ = ["authenticated_user", "bearer_token"]
