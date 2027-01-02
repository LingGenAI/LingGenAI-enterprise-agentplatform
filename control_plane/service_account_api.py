"""Admin routes for service accounts and service tokens (V1.1 B7).

All routes require a dashboard session holding ``service_accounts.manage``:

* ``GET /service-accounts`` — the org's service accounts with assigned roles and
  token inventory (token digests are never returned).
* ``POST /service-accounts`` — ``{"name","description","roles":["..."],"..."}``
  (``roles`` accepts role names or ids of built-in or org-local roles).
* ``POST /service-accounts/{id}`` — rename / redescribe / replace roles.
* ``POST /service-accounts/{id}/status`` — ``{"status":"active"|"disabled"}``:
  disabling fails all of its service tokens closed immediately.
* ``POST /service-accounts/{id}/tokens`` — ``{"name","expires_in_days","scopes"}``:
  returns the plaintext ``eap_svc_…`` token exactly once (only its digest is
  stored). ``scopes`` is a non-empty subset of ``agent.use`` (gateway surface,
  default), ``agent.read`` (gateway read-only surface: model listing, bootstrap,
  preset, skills, retrieval — no chat completions, no MCP tool calls) and
  ``console.read`` (management-plane audit surface, V1.2 C5).
* ``POST /service-accounts/{id}/tokens/{token_id}/revoke`` — revoke one token.

Service tokens authenticate on the gateway surface only (model gateway, context
service, presets, skills, MCP proxy, platform MCP endpoint); management routes
keep requiring an interactive session. Audit actions: ``service_account.create``,
``service_account.update``, ``service_account.status``, ``service_token.create``,
``service_token.revoke`` — never the token value.
"""

from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from . import service_accounts as sa_store
from .audit import record_event
from .database import Database
from .http_common import authenticated_user
from .rbac import has_permission


class ServiceAccountCreate(BaseModel):
    name: str
    description: str = ""
    roles: list[str] = []


class ServiceAccountUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    roles: list[str] | None = None


class ServiceAccountStatus(BaseModel):
    status: str


class ServiceTokenCreate(BaseModel):
    name: str
    expires_in_days: int = sa_store.DEFAULT_TTL_DAYS
    scopes: list[str] = list(sa_store.DEFAULT_SCOPES)


def _serialize_account(conn, account: sa_store.ServiceAccount) -> dict:
    tokens = [
        {
            "id": row[0],
            "name": row[1],
            "scopes": [scope for scope in (row[2] or "").split(",") if scope],
            "expires_at": row[3],
            "last_used_at": row[4],
            "created_at": row[5],
            "status": row[6],
        }
        for row in sa_store.list_service_tokens(conn, account.org_id, account.id)
    ]
    return {
        "id": account.id,
        "name": account.name,
        "description": account.description,
        "status": account.status,
        "roles": sa_store.service_account_roles(conn, account.id),
        "tokens": tokens,
        "last_used_at": account.last_used_at,
        "created_at": account.created_at,
    }


def register_service_account_routes(application: FastAPI, database: Database) -> None:
    def _require_admin(conn, user_id: str) -> None:
        if not has_permission(conn, user_id, "service_accounts.manage"):
            raise HTTPException(status_code=403, detail="service_accounts.manage is required")

    @application.get("/service-accounts")
    def service_account_inventory(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require_admin(conn, actor[1])
            return {
                "accounts": [
                    _serialize_account(conn, account)
                    for account in sa_store.list_service_accounts(conn, actor[5])
                ]
            }

    @application.post("/service-accounts", status_code=201)
    def service_account_create(
        body: ServiceAccountCreate, authorization: str | None = Header(default=None)
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_admin(conn, actor[1])
            try:
                account_id = sa_store.create_service_account(
                    conn,
                    org_id=actor[5],
                    name=body.name,
                    description=body.description,
                    roles=body.roles,
                    created_by=actor[1],
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            record_event(
                conn,
                action="service_account.create",
                actor_id=actor[1],
                org_id=actor[5],
                target=account_id,
                detail={"name": body.name, "roles": body.roles},
            )
            return {"service_account_id": account_id, "status": "active"}

    @application.post("/service-accounts/{account_id}")
    def service_account_update(
        account_id: str,
        body: ServiceAccountUpdate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_admin(conn, actor[1])
            try:
                updated = sa_store.update_service_account(
                    conn,
                    org_id=actor[5],
                    account_id=account_id,
                    name=body.name,
                    description=body.description,
                    roles=body.roles,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not updated:
                raise HTTPException(status_code=404, detail="service account not found")
            record_event(
                conn,
                action="service_account.update",
                actor_id=actor[1],
                org_id=actor[5],
                target=account_id,
                detail={"fields": sorted(body.model_fields_set)},
            )
            return {"service_account_id": account_id, "updated": True}

    @application.post("/service-accounts/{account_id}/status")
    def service_account_status(
        account_id: str,
        body: ServiceAccountStatus,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_admin(conn, actor[1])
            try:
                updated = sa_store.set_service_account_status(
                    conn, org_id=actor[5], account_id=account_id, status=body.status
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not updated:
                raise HTTPException(status_code=404, detail="service account not found")
            record_event(
                conn,
                action="service_account.status",
                actor_id=actor[1],
                org_id=actor[5],
                target=account_id,
                detail={"status": body.status},
            )
            return {"service_account_id": account_id, "status": body.status}

    @application.post("/service-accounts/{account_id}/tokens", status_code=201)
    def service_token_create(
        account_id: str,
        body: ServiceTokenCreate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_admin(conn, actor[1])
            try:
                issued = sa_store.create_service_token(
                    conn,
                    org_id=actor[5],
                    service_account_id=account_id,
                    name=body.name,
                    expires_in_days=body.expires_in_days,
                    scopes=body.scopes,
                )
            except LookupError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            record_event(
                conn,
                action="service_token.create",
                actor_id=actor[1],
                org_id=actor[5],
                target=issued.token_id,
                detail={
                    "service_account_id": account_id,
                    "name": issued.name,
                    "scopes": list(issued.scopes),
                    "expires_at": issued.expires_at.isoformat(),
                },
            )
            return {
                "token_id": issued.token_id,
                "token": issued.token,
                "name": issued.name,
                "scopes": list(issued.scopes),
                "expires_at": issued.expires_at.isoformat(),
            }

    @application.post("/service-accounts/{account_id}/tokens/{token_id}/revoke")
    def service_token_revoke(
        account_id: str,
        token_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_admin(conn, actor[1])
            revoked = sa_store.revoke_service_token(
                conn, org_id=actor[5], service_account_id=account_id, token_id=token_id
            )
            if not revoked:
                raise HTTPException(status_code=404, detail="service token not found")
            record_event(
                conn,
                action="service_token.revoke",
                actor_id=actor[1],
                org_id=actor[5],
                target=token_id,
                detail={"service_account_id": account_id},
            )
            return {"token_id": token_id, "status": "revoked"}


__all__ = ["register_service_account_routes"]
