"""Shared bearer-token helpers for control-plane HTTP routers."""

from __future__ import annotations

from fastapi import HTTPException

from .rbac import has_permission
from .sessions import verify_session
from .tokens import verify_gateway_token


def bearer_token(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(status_code=401, detail="missing bearer token")
    return token


def authenticated_user(conn, authorization: str | None) -> tuple:
    """Resolve the session row (id, user_id, expires_at, idp, status, org_id, username)."""

    row = verify_session(conn, bearer_token(authorization))
    if row is None:
        raise HTTPException(status_code=401, detail="unknown or expired session")
    return row


def gateway_actor(conn, authorization: str) -> tuple:
    """Resolve a gateway caller (dashboard session or PAT) holding ``agent.use``."""

    row = verify_gateway_token(conn, bearer_token(authorization))
    if row is None:
        raise HTTPException(status_code=401, detail="unknown or expired token")
    if not has_permission(conn, row[1], "agent.use"):
        raise HTTPException(status_code=403, detail="agent.use is required")
    return row


__all__ = ["authenticated_user", "bearer_token", "gateway_actor"]
