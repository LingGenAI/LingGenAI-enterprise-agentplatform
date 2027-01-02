"""Shared bearer-token helpers for control-plane HTTP routers."""

from __future__ import annotations

from fastapi import HTTPException

from .rbac import has_permission
from .service_accounts import GATEWAY_READ_SCOPES
from .sessions import verify_session
from .user_keys import verify_user_key
from .tokens import verify_gateway_token, verify_service_token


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


def console_actor(conn, authorization: str | None) -> tuple:
    """Management-plane caller: dashboard session or a ``console.read`` service token (V1.2 C5).

    Sessions keep the historical shape; a console-scoped service token resolves
    to the same 7-tuple with ``idp='service'`` and the service account id in the
    ``user_id`` slot, so per-route ``has_permission`` checks apply the account's
    roles unchanged. Route-level permission checks still decide what it may do.
    """

    token = bearer_token(authorization)
    row = verify_session(conn, token)
    if row is not None:
        return row
    row = verify_service_token(conn, token, require_any=("console.read",))
    if row is not None:
        return row
    raise HTTPException(status_code=401, detail="unknown or expired token")


def gateway_actor(conn, authorization: str, *, read: bool = False) -> tuple:
    """Resolve a gateway caller (session or PAT) holding ``agent.use``.

    ``read=True`` also admits service tokens scoped ``agent.read`` — the
    gateway's read-only surface (model listing, bootstrap, retrieval); chat
    completions and MCP tool calls keep requiring ``agent.use``.
    """

    require_any = GATEWAY_READ_SCOPES if read else None
    row = verify_gateway_token(conn, bearer_token(authorization), require_any=require_any)
    if row is None:
        raise HTTPException(status_code=401, detail="unknown or expired token")
    if not has_permission(conn, row[1], "agent.use"):
        raise HTTPException(status_code=403, detail="agent.use is required")
    return row


__all__ = ["authenticated_user", "bearer_token", "console_actor", "gateway_actor"]
