"""Admin/console routes for approvals and the credential pool (R6.3, R5.6).

Two real executors consume approved payloads: ``credential.issue`` stores the
key (its secret travels encrypted inside the approval payload, never plaintext)
and ``quota.overflow`` applies the originally requested policy raise. Other
triggers return the approved payload to the caller's own execution context.
All routes run in one transaction: an executor failure rolls back the
``completed`` transition with it, so an approved request stays retryable.
"""

from __future__ import annotations

from dataclasses import asdict

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .approvals import (
    ApprovalError,
    cancel,
    decide,
    define_flow,
    expire_due,
    flow_for_trigger,
    get_request,
    list_requests,
    request_approval,
    take_if_approved,
)
from .audit import record_event
from .config import ControlPlaneConfig
from .credentials import (
    CredentialCipher,
    add_credential,
    list_credentials,
    set_credential_status,
)
from .database import Database
from .http_common import authenticated_user
from .quota import upsert_policy
from .notifications import NotificationError, broadcast_notification
from .rbac import has_permission
from .user_keys import list_org_user_keys, revoke_org_user_key
from .resource_grants import can_manage


class AnnouncementCreate(BaseModel):
    """W32: an org-wide announcement (title is the subject line)."""

    title: str
    detail: str | None = None


class FlowDefinition(BaseModel):
    name: str
    trigger: str
    approver_role: str
    timeout_seconds: int = 86400


class ApprovalCreate(BaseModel):
    trigger: str
    payload: dict


class Decision(BaseModel):
    approved: bool


class CredentialCreate(BaseModel):
    provider: str
    label: str
    secret: str


class CredentialStatus(BaseModel):
    status: str


def _require(conn, user_id: str, permission: str) -> None:
    if not has_permission(conn, user_id, permission):
        raise HTTPException(status_code=403, detail=f"{permission} is required")


def _require_manage_credential(conn, user_id: str, org_id: str, credential_id: str) -> None:
    """Module permission or a delegated manage grant for this credential (V1.1 B8)."""

    if not can_manage(
        conn, org_id=org_id, resource_type="credential", resource_id=credential_id, actor_id=user_id
    ):
        raise HTTPException(status_code=403, detail="credentials.manage is required")


def _cipher(settings: ControlPlaneConfig) -> CredentialCipher:
    try:
        return CredentialCipher.from_config(settings.credential_encryption_key)
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _execute_credential_issue(settings: ControlPlaneConfig, conn, org_id: str, payload: dict) -> dict:
    cipher = _cipher(settings)
    credential_id = add_credential(
        conn,
        cipher,
        org_id=org_id,
        provider=payload["provider"],
        label=payload["label"],
        secret=cipher.decrypt(payload["secret_ciphertext"]),
        created_by=payload.get("created_by"),
    )
    record_event(conn, action="credential.issue", org_id=org_id, target=credential_id)
    return {"credential_id": credential_id}


def _execute_quota_overflow(conn, org_id: str, requester_id: str, payload: dict) -> dict:
    _validate_overflow_scope(org_id, requester_id, payload)
    policy_id = upsert_policy(
        conn,
        scope=payload["scope"],
        scope_id=payload["scope_id"],
        period=payload["period"],
        token_limit=payload.get("token_limit"),
        request_limit=payload.get("request_limit"),
        concurrency_limit=payload.get("concurrency_limit"),
        overflow_action=payload.get("overflow_action", "block"),
        degrade_model=payload.get("degrade_model"),
    )
    record_event(
        conn, action="quota.change", actor_id=requester_id, org_id=org_id,
        target=policy_id, detail={"source": "quota.overflow"},
    )
    return {"policy_id": policy_id}


def _validate_overflow_scope(org_id: str, requester_id: str, payload: dict) -> None:
    """Overflow raises may only target the requester or their own org."""

    scope, scope_id = payload.get("scope"), payload.get("scope_id")
    allowed = (scope == "user" and scope_id == requester_id) or (
        scope == "org" and scope_id == org_id
    )
    if not allowed:
        raise ApprovalError(
            "overflow requests may only target the requester or their own org",
            status_code=403,
        )


def register_admin_routes(
    application: FastAPI,
    database: Database,
    settings: ControlPlaneConfig,
) -> None:
    @application.get("/admin/user-keys")
    def org_user_keys(
        authorization: str | None = Header(default=None),
    ) -> dict:
        """Every user key in the caller's org (W26 governance view)."""

        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "users.manage")
            return {"keys": list_org_user_keys(conn, org_id=actor[5])}

    @application.post("/admin/user-keys/{key_id}/revoke")
    def org_user_key_revoke(
        key_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        """Revoke any org key on an admin's behalf (immediate, audited)."""

        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "users.manage")
            owner = revoke_org_user_key(
                conn, org_id=actor[5], key_id=key_id, actor_id=actor[1]
            )
            if owner is None:
                raise HTTPException(
                    status_code=404, detail="key not found in this organization"
                )
            return {"revoked": True, "owner_id": owner}

    @application.post("/admin/announcements", status_code=201)
    def send_announcement(
        body: AnnouncementCreate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        """W32: one announcement to every active user of the caller's org."""

        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "users.manage")
            try:
                recipients = broadcast_notification(
                    conn,
                    org_id=actor[5],
                    actor_id=actor[1],
                    title=body.title,
                    detail={"body": body.detail} if body.detail else None,
                )
            except NotificationError as exc:
                raise HTTPException(
                    status_code=exc.status_code, detail=str(exc)
                ) from exc
            return {"sent": True, "recipients": len(recipients)}

    @application.post("/approvals/flows")
    def create_flow(
        body: FlowDefinition,
        authorization: str | None = Header(default=None),
    ) -> dict[str, str]:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "roles.manage")
            try:
                flow_id = define_flow(
                    conn,
                    org_id=actor[5],
                    name=body.name,
                    trigger=body.trigger,
                    approver_role=body.approver_role,
                    timeout_seconds=body.timeout_seconds,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {"flow_id": flow_id}

    @application.get("/approvals")
    def approvals_inbox(
        box: str = "mine",
        status: str | None = None,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            expire_due(conn)
            if box == "inbox":
                _require(conn, actor[1], "approvals.handle")
                requests = list_requests(conn, org_id=actor[5], status=status)
            elif box == "mine":
                requests = list_requests(conn, org_id=actor[5], requester_id=actor[1], status=status)
            else:
                raise HTTPException(status_code=400, detail="box must be mine or inbox")
            return {"requests": [asdict(item) for item in requests]}

    @application.get("/approvals/{request_id}")
    def approval_detail(
        request_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            expire_due(conn)
            try:
                request = get_request(conn, request_id)
            except ApprovalError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            if request.requester_id != actor[1]:
                _require(conn, actor[1], "approvals.handle")
            return asdict(request)

    @application.post("/approvals", status_code=201)
    def create_approval(
        body: ApprovalCreate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            try:
                if body.trigger == "quota.overflow":
                    _validate_overflow_scope(actor[5], actor[1], body.payload)
                request = request_approval(
                    conn,
                    org_id=actor[5],
                    trigger=body.trigger,
                    requester_id=actor[1],
                    payload=body.payload,
                )
            except ApprovalError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            return asdict(request)

    @application.post("/approvals/{request_id}/decision")
    def decide_approval(
        request_id: str,
        body: Decision,
        authorization: str | None = Header(default=None),
    ) -> dict[str, str]:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "approvals.handle")
            try:
                status = decide(conn, request_id, approver_id=actor[1], approved=body.approved)
            except ApprovalError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            return {"status": status}

    @application.post("/approvals/{request_id}/cancel")
    def cancel_approval(
        request_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, str]:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            try:
                cancel(conn, request_id, requester_id=actor[1])
            except ApprovalError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            return {"status": "cancelled"}

    @application.post("/approvals/{request_id}/execute")
    def execute_approval(
        request_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            try:
                request = get_request(conn, request_id)
                trigger = conn.execute(
                    "SELECT trigger FROM approval_flows WHERE id = ?",
                    (request.flow_id,),
                ).fetchone()[0]
                payload = take_if_approved(conn, request_id, requester_id=actor[1])
                if trigger == "credential.issue":
                    return _execute_credential_issue(settings, conn, request.org_id, payload)
                if trigger == "quota.overflow":
                    return _execute_quota_overflow(conn, request.org_id, actor[1], payload)
                return {"payload": payload}
            except ApprovalError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @application.post("/credentials")
    def create_credential(
        body: CredentialCreate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "credentials.manage")
            cipher = _cipher(settings)
            if flow_for_trigger(conn, actor[5], "credential.issue") is not None:
                request = request_approval(
                    conn,
                    org_id=actor[5],
                    trigger="credential.issue",
                    requester_id=actor[1],
                    payload={
                        "provider": body.provider,
                        "label": body.label,
                        "secret_ciphertext": cipher.encrypt(body.secret),
                        "created_by": actor[1],
                    },
                )
                return JSONResponse(status_code=202, content=asdict(request))
            credential_id = add_credential(
                conn,
                cipher,
                org_id=actor[5],
                provider=body.provider,
                label=body.label,
                secret=body.secret,
                created_by=actor[1],
            )
            record_event(
                conn, action="credential.issue", actor_id=actor[1],
                org_id=actor[5], target=credential_id,
            )
            return {"credential_id": credential_id, "status": "active"}

    @application.get("/credentials")
    def credentials_inventory(
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "credentials.manage")
            rows = list_credentials(conn, actor[5])
            return {
                "credentials": [
                    {
                        "id": row[0], "label": row[1], "provider": row[2],
                        "key_hint": row[3], "status": row[4],
                        "use_count": row[5], "last_used_at": row[6],
                    }
                    for row in rows
                ]
            }

    @application.post("/credentials/{credential_id}/status")
    def credential_status(
        credential_id: str,
        body: CredentialStatus,
        authorization: str | None = Header(default=None),
    ) -> dict[str, str]:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage_credential(conn, actor[1], actor[5], credential_id)
            try:
                set_credential_status(conn, credential_id, body.status)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            record_event(
                conn, action="credential.status", actor_id=actor[1],
                org_id=actor[5], target=credential_id, detail={"status": body.status},
            )
            return {"status": body.status}


__all__ = ["register_admin_routes"]
