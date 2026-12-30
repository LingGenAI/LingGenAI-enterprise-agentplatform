"""Tenant runtime isolation routes: declare, roll out and inspect sandbox policy.

Writing a user-scoped policy immediately rolls it out to that tenant's own
Profile config, so the next sandbox start runs with the declared posture.
Organization defaults apply to every tenant without an override; the explicit
``/runtime/policies/apply`` route re-rolls a profile after the org default
changes.
"""

from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from .audit import record_event
from .config import ControlPlaneConfig
from .database import Database
from .http_common import authenticated_user
from .rbac import has_permission, user_role_names
from .tenant_runtime import (
    RuntimePolicyError,
    apply_to_profile,
    effective_policy,
    isolation_report,
    list_policies,
    upsert_policy,
)

__all__ = ["register_runtime_routes"]


class RuntimePolicyInput(BaseModel):
    scope: str
    scope_id: str
    backend: str = "docker"
    network_mode: str = "egress"
    enforce_egress: bool = True
    cpu: float = 1.0
    memory_mb: int = 2048
    disk_mb: int = 10240


class RuntimeApplyInput(BaseModel):
    user_id: str


def _require(conn, user_id: str, permission: str) -> None:
    if not has_permission(conn, user_id, permission):
        raise HTTPException(status_code=403, detail=f"{permission} is required")


def _http_error(exc: RuntimePolicyError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


def _check_scope_boundary(conn, actor, scope: str, scope_id: str) -> None:
    """Org defaults and user overrides stay inside the caller's organization."""

    if scope == "org":
        if scope_id != actor[5] and "platform_admin" not in user_role_names(conn, actor[1]):
            raise HTTPException(status_code=403, detail="cannot write another organization's policy")
        return
    owner = conn.execute("SELECT org_id FROM users WHERE id = ?", (scope_id,)).fetchone()
    if owner is None or owner[0] != actor[5]:
        raise HTTPException(status_code=404, detail="user not found in your organization")


def register_runtime_routes(
    application: FastAPI,
    database: Database,
    settings: ControlPlaneConfig,
) -> None:
    @application.put("/runtime/policies")
    def put_policy(body: RuntimePolicyInput, authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "users.manage")
            _check_scope_boundary(conn, actor, body.scope, body.scope_id)
            fields = body.model_dump(exclude={"scope", "scope_id"})
            try:
                policy = upsert_policy(
                    conn, scope=body.scope, scope_id=body.scope_id, actor_id=actor[1], **fields
                )
                applied = (
                    apply_to_profile(conn, body.scope_id) if body.scope == "user" else None
                )
            except RuntimePolicyError as exc:
                raise _http_error(exc) from exc
            record_event(
                conn,
                action="runtime.policy",
                actor_id=actor[1],
                org_id=actor[5],
                target=f"{body.scope}:{body.scope_id}",
                detail=policy.to_dict(),
            )
            return {"policy": policy.to_dict(), "applied": applied}

    @application.get("/runtime/policies")
    def get_policies(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "users.manage")
            return {"policies": list_policies(conn, actor[5])}

    @application.post("/runtime/policies/apply")
    def apply_policy(body: RuntimeApplyInput, authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "users.manage")
            _check_scope_boundary(conn, actor, "user", body.user_id)
            try:
                policy = effective_policy(conn, body.user_id)
                applied = apply_to_profile(conn, body.user_id)
            except RuntimePolicyError as exc:
                raise _http_error(exc) from exc
            if applied is None:
                raise HTTPException(status_code=404, detail="no runtime policy declared for this user")
            record_event(
                conn,
                action="runtime.apply",
                actor_id=actor[1],
                org_id=actor[5],
                target=body.user_id,
                detail=policy.to_dict() if policy else {},
            )
            return {"applied": applied}

    @application.get("/runtime/me")
    def runtime_me(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            try:
                return isolation_report(conn, actor[1])
            except RuntimePolicyError as exc:
                raise _http_error(exc) from exc
