"""Admin routes for resource-level grants (V1.1 B8).

Grant administration requires the module permission of the resource type
(``presets.manage``, ``skills.manage``, ``context.manage``, ``models.manage``,
``credentials.manage``) — a delegated manager cannot re-delegate.

* ``GET /resource-grants?resource_type=&resource_id=`` — grants of one resource
  with principal labels.
* ``POST /resource-grants`` — ``{"resource_type","resource_id","principal_type",
  "principal_id","level":"access"|"manage","expires_at":ISO-8601 optional}``; upserts
  the grant level and expiry (an omitted ``expires_at`` clears an existing expiry;
  invalid/past timestamps answer 400). ``preset``/``skill`` only accept
  ``level=manage``. Audit ``resource_grant.create`` (includes ``expires_at``).
  Expired grants stay listed with ``"expired": true`` and match nothing.
* ``POST /resource-grants/revoke`` — same keys without ``level``; 404 when absent.
  Audit ``resource_grant.revoke``.
"""

from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException, Query
from pydantic import BaseModel

from . import resource_grants as store
from .audit import record_event
from .database import Database
from .http_common import authenticated_user
from .rbac import has_permission


class GrantInput(BaseModel):
    resource_type: str
    resource_id: str
    principal_type: str
    principal_id: str
    level: str = "access"
    expires_at: str | None = None


class GrantRevoke(BaseModel):
    resource_type: str
    resource_id: str
    principal_type: str
    principal_id: str


def register_resource_grant_routes(application: FastAPI, database: Database) -> None:
    def _require_grant_admin(conn, actor: tuple, resource_type: str) -> None:
        permission = store.RESOURCE_PERMISSIONS.get(resource_type)
        if permission is None:
            raise HTTPException(
                status_code=400,
                detail=f"resource_type must be one of {sorted(store.RESOURCE_PERMISSIONS)}",
            )
        if not has_permission(conn, actor[1], permission):
            raise HTTPException(status_code=403, detail=f"{permission} is required")

    @application.get("/resource-grants")
    def resource_grant_list(
        resource_type: str = Query(...),
        resource_id: str = Query(...),
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require_grant_admin(conn, actor, resource_type)
            grants = store.list_grants(conn, actor[5], resource_type, resource_id)
            return {
                "resource_type": resource_type,
                "resource_id": resource_id,
                "grants": [store.serialize_grant(grant) for grant in grants],
            }

    @application.post("/resource-grants", status_code=201)
    def resource_grant_create(
        body: GrantInput, authorization: str | None = Header(default=None)
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_grant_admin(conn, actor, body.resource_type)
            try:
                grant_id = store.grant_resource(
                    conn,
                    org_id=actor[5],
                    resource_type=body.resource_type,
                    resource_id=body.resource_id,
                    principal_type=body.principal_type,
                    principal_id=body.principal_id,
                    level=body.level,
                    granted_by=actor[1],
                    expires_at=body.expires_at,
                )
            except LookupError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            grant = next(
                (
                    item
                    for item in store.list_grants(conn, actor[5], body.resource_type, body.resource_id)
                    if item.id == grant_id
                ),
                None,
            )
            record_event(
                conn,
                action="resource_grant.create",
                actor_id=actor[1],
                org_id=actor[5],
                target=body.resource_id,
                detail={
                    "resource_type": body.resource_type,
                    "principal_type": body.principal_type,
                    "principal_id": body.principal_id,
                    "level": body.level,
                    "expires_at": grant.expires_at if grant is not None else body.expires_at,
                },
            )
            return {
                "grant_id": grant_id,
                "grant": store.serialize_grant(grant) if grant is not None else None,
            }

    @application.post("/resource-grants/revoke")
    def resource_grant_revoke(
        body: GrantRevoke, authorization: str | None = Header(default=None)
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_grant_admin(conn, actor, body.resource_type)
            revoked = store.revoke_grant(
                conn,
                org_id=actor[5],
                resource_type=body.resource_type,
                resource_id=body.resource_id,
                principal_type=body.principal_type,
                principal_id=body.principal_id,
            )
            if not revoked:
                raise HTTPException(status_code=404, detail="resource grant not found")
            record_event(
                conn,
                action="resource_grant.revoke",
                actor_id=actor[1],
                org_id=actor[5],
                target=body.resource_id,
                detail={
                    "resource_type": body.resource_type,
                    "principal_type": body.principal_type,
                    "principal_id": body.principal_id,
                },
            )
            return {"resource_type": body.resource_type, "resource_id": body.resource_id, "revoked": True}


__all__ = ["register_resource_grant_routes"]
