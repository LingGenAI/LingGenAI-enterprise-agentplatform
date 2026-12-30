"""Trial lifecycle routes: invite management, self-serve registration, conversion.

Invites and trial administration follow the directory API's permission and
organization boundary rules. Registration is the one unauthenticated route; it
is invite-only (never open signup) and can be switched off entirely with
``EAP_TRIAL_REGISTRATION_ENABLED=false``.
"""

from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from .audit import record_event
from .config import ControlPlaneConfig
from .database import Database
from .http_common import authenticated_user
from .invites import InviteError, create_invite, list_invites, revoke_invite
from .license import LicenseError
from .profiles import ProfileLifecycle
from .rbac import has_permission, user_role_names
from .trial import (
    TrialError,
    convert_trial,
    extend_trial,
    register_trial,
)

__all__ = ["register_trial_routes"]


class InviteCreate(BaseModel):
    role: str = "user"
    trial_days: int | None = None
    max_uses: int = 1
    ttl_seconds: int | None = None
    org_id: str | None = None


class TrialRegister(BaseModel):
    code: str
    username: str
    password: str


class TrialAction(BaseModel):
    action: str
    days: int | None = None


def _require(conn, user_id: str, permission: str) -> None:
    if not has_permission(conn, user_id, permission):
        raise HTTPException(status_code=403, detail=f"{permission} is required")


def _is_platform_admin(conn, user_id: str) -> bool:
    return "platform_admin" in user_role_names(conn, user_id)


def _same_org_user(conn, actor_org: str, user_id: str) -> None:
    row = conn.execute("SELECT org_id FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None or row[0] != actor_org:
        raise HTTPException(status_code=404, detail="user not found in your organization")


def _target_org(conn, actor, requested: str | None) -> str:
    if requested is None or requested == actor[5]:
        return actor[5]
    if not _is_platform_admin(conn, actor[1]):
        raise HTTPException(status_code=403, detail="cross-organization invites are platform-admin only")
    return requested


def _http_error(exc: InviteError | TrialError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


def register_trial_routes(
    application: FastAPI,
    database: Database,
    settings: ControlPlaneConfig,
) -> None:
    lifecycle = ProfileLifecycle()

    @application.post("/invites", status_code=201)
    def create_invite_api(body: InviteCreate, authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "users.manage")
            org_id = _target_org(conn, actor, body.org_id)
            try:
                issued = create_invite(
                    conn,
                    org_id,
                    role=body.role,
                    trial_days=body.trial_days or settings.trial_days,
                    created_by=actor[1],
                    max_uses=body.max_uses,
                    ttl_seconds=body.ttl_seconds,
                )
            except InviteError as exc:
                raise _http_error(exc) from exc
            record_event(
                conn,
                action="invite.create",
                actor_id=actor[1],
                org_id=org_id,
                target=issued.invite_id,
                detail={"role": issued.role, "trial_days": issued.trial_days},
            )
            return {
                "id": issued.invite_id,
                "code": issued.code,
                "org_id": issued.org_id,
                "role": issued.role,
                "trial_days": issued.trial_days,
                "expires_at": issued.expires_at.isoformat(),
            }

    @application.get("/invites")
    def list_invites_api(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "users.manage")
            return {"invites": list_invites(conn, actor[5])}

    @application.post("/invites/{invite_id}/revoke")
    def revoke_invite_api(invite_id: str, authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "users.manage")
            owned = conn.execute(
                "SELECT org_id FROM trial_invites WHERE id = ?", (invite_id,)
            ).fetchone()
            if owned is None or (owned[0] != actor[5] and not _is_platform_admin(conn, actor[1])):
                raise HTTPException(status_code=404, detail="invite not found")
            try:
                revoke_invite(conn, invite_id)
            except InviteError as exc:
                raise _http_error(exc) from exc
            record_event(
                conn,
                action="invite.revoke",
                actor_id=actor[1],
                org_id=owned[0],
                target=invite_id,
            )
            return {"revoked": True}

    @application.post("/auth/trial/register", status_code=201)
    def trial_register_api(body: TrialRegister) -> dict:
        if not settings.trial_registration_enabled:
            raise HTTPException(status_code=403, detail="trial registration is disabled")
        if len(body.password) < settings.password_min_length:
            raise HTTPException(
                status_code=400,
                detail=f"password must be at least {settings.password_min_length} characters",
            )
        with database.connect() as conn, conn:
            try:
                user_id = register_trial(
                    conn,
                    code=body.code,
                    username=body.username,
                    password=body.password,
                    lifecycle=lifecycle,
                    license_service=application.state.license,
                )
            except (InviteError, TrialError) as exc:
                raise _http_error(exc) from exc
            except LicenseError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            except (ValueError, KeyError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {"id": user_id, "profile_id": user_id}

    @application.post("/users/{user_id}/trial")
    def trial_action_api(
        user_id: str, body: TrialAction, authorization: str | None = Header(default=None)
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "users.manage")
            _same_org_user(conn, actor[5], user_id)
            try:
                if body.action == "convert":
                    convert_trial(conn, user_id, actor_id=actor[1], lifecycle=lifecycle)
                    return {"status": "converted"}
                if body.action == "extend":
                    expires_at = extend_trial(
                        conn,
                        user_id,
                        days=body.days or settings.trial_days,
                        actor_id=actor[1],
                        lifecycle=lifecycle,
                    )
                    return {"status": "active", "trial_expires_at": expires_at}
            except TrialError as exc:
                raise _http_error(exc) from exc
            raise HTTPException(status_code=400, detail="action must be convert or extend")
