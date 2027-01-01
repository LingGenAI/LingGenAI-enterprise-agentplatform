"""Directory administration routes: orgs, users, roles, quota policies (R7.2).

Thin HTTP layer over the existing domain modules. Every route enforces the
matching permission and the caller's organization boundary; writes emit audit
events. User creation goes through ``ProfileLifecycle`` so an account is
provisioned with its own Hermes Profile, never a shared one.
"""

from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from .audit import record_event
from .config import ControlPlaneConfig
from .database import Database
from .hr import HrError, offboard_user
from .http_common import authenticated_user
from .license import LicenseError
from .profiles import ProfileLifecycle
from .quota import upsert_policy
from .rbac import (
    assign_role,
    create_organization,
    create_role,
    create_team,
    create_user,
    has_permission,
    revoke_role,
    user_role_names,
)
from .security import hash_password, validate_password_strength

__all__ = ["register_directory_routes"]


class OrgCreate(BaseModel):
    name: str


class OrgStatus(BaseModel):
    status: str


class OffboardBody(BaseModel):
    successor_id: str | None = None


class TeamCreate(BaseModel):
    name: str
    parent_id: str | None = None


class UserCreate(BaseModel):
    username: str
    password: str | None = None
    team_id: str | None = None
    subject: str | None = None


class UserStatus(BaseModel):
    status: str


class PasswordReset(BaseModel):
    """W31: admin password reset (strength-checked, unlocks the account)."""

    new_password: str


class RoleAssignment(BaseModel):
    role: str
    action: str = "assign"


class RoleCreate(BaseModel):
    name: str
    permissions: list[str] = []


class PolicyInput(BaseModel):
    scope: str
    scope_id: str
    period: str
    token_limit: int | None = None
    request_limit: int | None = None
    concurrency_limit: int | None = None
    overflow_action: str = "block"
    degrade_model: str | None = None


def _require(conn, user_id: str, permission: str) -> None:
    if not has_permission(conn, user_id, permission):
        raise HTTPException(status_code=403, detail=f"{permission} is required")


def _is_platform_admin(conn, user_id: str) -> bool:
    return "platform_admin" in user_role_names(conn, user_id)


def _domain_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (ValueError, KeyError)):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=409, detail=str(exc))


def _same_org_user(conn, actor_org: str, user_id: str) -> None:
    row = conn.execute("SELECT org_id FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None or row[0] != actor_org:
        raise HTTPException(status_code=404, detail="user not found in your organization")


def register_directory_routes(
    application: FastAPI,
    database: Database,
    settings: ControlPlaneConfig,
) -> None:
    lifecycle = ProfileLifecycle()

    @application.get("/orgs")
    def list_orgs(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "users.manage")
            if _is_platform_admin(conn, actor[1]):
                rows = conn.execute("SELECT id, name, status FROM organizations ORDER BY name").fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, name, status FROM organizations WHERE id = ?", (actor[5],)
                ).fetchall()
            return {"organizations": [{"id": r[0], "name": r[1], "status": r[2]} for r in rows]}

    @application.post("/orgs", status_code=201)
    def create_org(body: OrgCreate, authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            if not _is_platform_admin(conn, actor[1]):
                raise HTTPException(status_code=403, detail="platform_admin is required")
            try:
                org_id = create_organization(conn, body.name)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            record_event(conn, action="org.create", actor_id=actor[1], org_id=org_id, target=org_id)
            return {"id": org_id, "name": body.name}

    @application.post("/orgs/{org_id}/status")
    def org_status(
        org_id: str, body: OrgStatus, authorization: str | None = Header(default=None)
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            if not _is_platform_admin(conn, actor[1]):
                raise HTTPException(status_code=403, detail="platform_admin is required")
            if body.status not in ("active", "disabled"):
                raise HTTPException(status_code=400, detail="status must be active or disabled")
            conn.execute("UPDATE organizations SET status = ? WHERE id = ?", (body.status, org_id))
            record_event(
                conn, action="org.status", actor_id=actor[1], org_id=org_id,
                target=org_id, detail={"status": body.status},
            )
            return {"status": body.status}

    @application.post("/teams", status_code=201)
    def create_team_api(body: TeamCreate, authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "users.manage")
            try:
                team_id = create_team(conn, actor[5], body.name, parent_id=body.parent_id)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            record_event(conn, action="team.create", actor_id=actor[1], org_id=actor[5], target=team_id)
            return {"id": team_id}

    @application.get("/users")
    def list_users(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "users.manage")
            rows = conn.execute(
                "SELECT id, username, status, team_id, profile_id FROM users WHERE org_id = ? ORDER BY username",
                (actor[5],),
            ).fetchall()
            return {
                "users": [
                    {
                        "id": r[0], "username": r[1], "status": r[2],
                        "team_id": r[3], "profile_id": r[4],
                        "roles": user_role_names(conn, r[0]),
                    }
                    for r in rows
                ]
            }

    @application.post("/users", status_code=201)
    def create_user_api(body: UserCreate, authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "users.manage")
            # W30: the external entry enforces the local-password baseline
            # BEFORE hashing; internal callers (seed, tooling) are trusted.
            weak = validate_password_strength(body.password)
            if weak is not None:
                raise HTTPException(status_code=400, detail=weak)
            try:
                application.state.license.enforce_provision(conn)
                user_id = lifecycle.provision_user(
                    conn,
                    actor[5],
                    body.username,
                    subject=body.subject,
                    team_id=body.team_id,
                    password_hash=hash_password(body.password) if body.password else None,
                )
            except LicenseError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            except (ValueError, KeyError, RuntimeError) as exc:
                raise _domain_error(exc) from exc
            record_event(
                conn, action="user.provision", actor_id=actor[1], org_id=actor[5],
                target=user_id, detail={"source": "console"},
            )
            return {"id": user_id, "profile_id": user_id}

    @application.post("/users/{user_id}/status")
    def user_status(
        user_id: str, body: UserStatus, authorization: str | None = Header(default=None)
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "users.manage")
            _same_org_user(conn, actor[5], user_id)
            if body.status == "disabled":
                lifecycle.freeze_user(conn, user_id)
            elif body.status == "active":
                lifecycle.resume_user(conn, user_id)
            else:
                raise HTTPException(status_code=400, detail="status must be active or disabled")
            record_event(
                conn, action="user.status", actor_id=actor[1], org_id=actor[5],
                target=user_id, detail={"status": body.status},
            )
            return {"status": body.status}

    @application.post("/users/{user_id}/password-reset")
    def user_password_reset(
        user_id: str,
        body: PasswordReset,
        authorization: str | None = Header(default=None),
    ) -> dict:
        """W31: admin password reset — also unlocks the failure lockout."""

        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "users.manage")
            _same_org_user(conn, actor[5], user_id)
            weak = validate_password_strength(body.new_password)
            if weak is not None:
                raise HTTPException(status_code=400, detail=weak)
            updated = conn.execute(
                "UPDATE users SET password_hash = ?, failed_login_count = 0, "
                "locked_until = NULL WHERE id = ?",
                (hash_password(body.new_password), user_id),
            )
            if updated.rowcount == 0:
                raise HTTPException(status_code=404, detail="user not found")
            record_event(
                conn, action="user.password_reset", actor_id=actor[1], org_id=actor[5],
                target=user_id, detail={"via": "admin"},
            )
            return {"reset": True, "unlocked": True}

    @application.post("/users/{user_id}/offboard")
    def user_offboard(
        user_id: str,
        body: OffboardBody,
        authorization: str | None = Header(default=None),
    ) -> dict:
        """A2-1: reclaim sessions, agent credentials and ownership in one call."""

        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "users.manage")
            _same_org_user(conn, actor[5], user_id)
            try:
                result = offboard_user(
                    conn,
                    org_id=actor[5],
                    user_id=user_id,
                    successor_id=body.successor_id,
                    actor_id=actor[1],
                )
            except HrError as exc:
                raise HTTPException(
                    status_code=exc.status_code, detail=str(exc)
                ) from exc
            return result

    @application.post("/users/{user_id}/roles")
    def user_roles(
        user_id: str, body: RoleAssignment, authorization: str | None = Header(default=None)
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "roles.manage")
            _same_org_user(conn, actor[5], user_id)
            role = conn.execute(
                "SELECT id FROM roles WHERE name = ? AND (org_id = ? OR (org_id IS NULL AND builtin = 1))",
                (body.role, actor[5]),
            ).fetchone()
            if role is None:
                raise HTTPException(status_code=404, detail="unknown role")
            try:
                if body.action == "assign":
                    assign_role(conn, user_id, role[0])
                elif body.action == "revoke":
                    revoke_role(conn, user_id, role[0])
                else:
                    raise HTTPException(status_code=400, detail="action must be assign or revoke")
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            record_event(
                conn, action="role.assign" if body.action == "assign" else "role.revoke",
                actor_id=actor[1], org_id=actor[5], target=user_id, detail={"role": body.role},
            )
            return {"status": "ok"}

    @application.get("/roles")
    def list_roles(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "roles.manage")
            rows = conn.execute(
                """
                SELECT id, name, builtin, org_id FROM roles
                WHERE org_id = ? OR (org_id IS NULL AND builtin = 1)
                ORDER BY builtin DESC, name
                """,
                (actor[5],),
            ).fetchall()
            return {
                "roles": [
                    {
                        "id": r[0], "name": r[1], "builtin": bool(r[2]), "org_id": r[3],
                        "permissions": [
                            p[0]
                            for p in conn.execute(
                                "SELECT permission_code FROM role_permissions WHERE role_id = ? ORDER BY permission_code",
                                (r[0],),
                            ).fetchall()
                        ],
                    }
                    for r in rows
                ]
            }

    @application.post("/roles", status_code=201)
    def create_role_api(body: RoleCreate, authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "roles.manage")
            try:
                role_id = create_role(
                    conn, body.name, org_id=actor[5], permissions=set(body.permissions)
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            record_event(
                conn, action="role.create", actor_id=actor[1], org_id=actor[5],
                target=role_id, detail={"permissions": body.permissions},
            )
            return {"id": role_id}

    @application.get("/quota/policies")
    def list_policies(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "quota.manage")
            rows = conn.execute(
                """
                SELECT scope, scope_id, period, token_limit, request_limit,
                       concurrency_limit, overflow_action, degrade_model
                FROM quota_policies
                WHERE (scope = 'org' AND scope_id = ?)
                   OR (scope = 'user' AND scope_id IN (SELECT id FROM users WHERE org_id = ?))
                   OR (scope = 'role' AND scope_id IN (
                       SELECT id FROM roles WHERE org_id = ? OR org_id IS NULL
                   ))
                ORDER BY scope, scope_id, period
                """,
                (actor[5], actor[5], actor[5]),
            ).fetchall()
            return {
                "policies": [
                    {
                        "scope": r[0], "scope_id": r[1], "period": r[2],
                        "token_limit": r[3], "request_limit": r[4],
                        "concurrency_limit": r[5], "overflow_action": r[6], "degrade_model": r[7],
                    }
                    for r in rows
                ]
            }

    @application.post("/quota/policies")
    def set_policy(body: PolicyInput, authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "quota.manage")
            if body.scope == "org" and body.scope_id != actor[5]:
                raise HTTPException(status_code=403, detail="cannot write another organization's policy")
            try:
                policy_id = upsert_policy(conn, **body.model_dump())
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            record_event(
                conn, action="quota.change", actor_id=actor[1], org_id=actor[5],
                target=policy_id, detail=body.model_dump(),
            )
            return {"policy_id": policy_id}
