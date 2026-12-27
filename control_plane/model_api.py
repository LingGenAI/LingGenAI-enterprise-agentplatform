"""Admin routes for the enterprise model catalog (V1.1).

Admins register what the enterprise model gateway serves: a gateway-facing model
name mapped to an upstream chat-completions URL + upstream model id, authorized
through the org's credential pool (provider pool). ``GET /v1/models`` in
``model_gateway.py`` is the distribution surface for clients.
"""

from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from .audit import record_event
from .database import Database
from .http_common import authenticated_user
from .model_catalog import (
    ModelEntry,
    create_model,
    list_models,
    set_model_pricing,
    set_model_status,
    set_model_visible_roles,
    update_model,
)
from .rbac import has_permission
from .resource_grants import can_manage


class ModelCreate(BaseModel):
    name: str
    provider: str
    upstream_url: str
    display_name: str = ""
    upstream_model: str = ""
    visible_roles: list[str] = []
    input_price_per_1k: float | None = None
    output_price_per_1k: float | None = None
    kind: str = "chat"


class ModelUpdate(BaseModel):
    display_name: str = ""
    provider: str = ""
    upstream_url: str = ""
    upstream_model: str = ""
    kind: str = ""
    visible_roles: list[str] | None = None
    input_price_per_1k: float | None = None
    output_price_per_1k: float | None = None


class ModelStatus(BaseModel):
    status: str


def _require(conn, user_id: str, permission: str) -> None:
    if not has_permission(conn, user_id, permission):
        raise HTTPException(status_code=403, detail=f"{permission} is required")


def _require_manage(conn, user_id: str, org_id: str, model_id: str) -> None:
    """Module permission or a delegated manage grant for this model (V1.1 B8)."""

    if not can_manage(conn, org_id=org_id, resource_type="model", resource_id=model_id, actor_id=user_id):
        raise HTTPException(status_code=403, detail="models.manage is required")


def _serialize(entry: ModelEntry) -> dict:
    return {
        "id": entry.id,
        "name": entry.name,
        "display_name": entry.display_name,
        "provider": entry.provider,
        "upstream_url": entry.upstream_url,
        "upstream_model": entry.upstream_model,
        "status": entry.status,
        "kind": entry.kind,
        "visible_roles": list(entry.visible_roles),
        "input_price_per_1k": entry.input_price_per_1k,
        "output_price_per_1k": entry.output_price_per_1k,
    }


def register_model_routes(application: FastAPI, database: Database) -> None:
    @application.get("/models")
    def models_inventory(
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "models.manage")
            return {
                "models": [_serialize(entry) for entry in list_models(conn, actor[5])]
            }

    @application.post("/models")
    def model_create(
        body: ModelCreate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "models.manage")
            try:
                model_id = create_model(
                    conn,
                    org_id=actor[5],
                    name=body.name,
                    display_name=body.display_name,
                    provider=body.provider,
                    upstream_url=body.upstream_url,
                    upstream_model=body.upstream_model or None,
                    input_price_per_1k=body.input_price_per_1k,
                    output_price_per_1k=body.output_price_per_1k,
                    visible_roles=body.visible_roles,
                    kind=body.kind,
                    created_by=actor[1],
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            record_event(
                conn,
                action="model.create",
                actor_id=actor[1],
                org_id=actor[5],
                target=model_id,
                detail={"name": body.name, "provider": body.provider, "kind": body.kind},
            )
            return {"model_id": model_id, "status": "active"}

    @application.post("/models/{model_id}/status")
    def model_status(
        model_id: str,
        body: ModelStatus,
        authorization: str | None = Header(default=None),
    ) -> dict[str, str]:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], model_id)
            try:
                updated = set_model_status(
                    conn, org_id=actor[5], model_id=model_id, status=body.status
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not updated:
                raise HTTPException(status_code=404, detail="model not found")
            record_event(
                conn,
                action="model.status",
                actor_id=actor[1],
                org_id=actor[5],
                target=model_id,
                detail={"status": body.status},
            )
            return {"model_id": model_id, "status": body.status}

    @application.post("/models/{model_id}")
    def model_update(
        model_id: str,
        body: ModelUpdate,
        authorization: str | None = Header(default=None),
    ) -> dict[str, object]:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], model_id)
            try:
                updated = update_model(
                    conn,
                    org_id=actor[5],
                    model_id=model_id,
                    display_name=body.display_name or None,
                    provider=body.provider or None,
                    upstream_url=body.upstream_url or None,
                    upstream_model=body.upstream_model or None,
                    kind=body.kind or None,
                )
                if updated and "visible_roles" in body.model_fields_set and body.visible_roles is not None:
                    updated = set_model_visible_roles(
                        conn, org_id=actor[5], model_id=model_id, roles=body.visible_roles
                    )
                if updated and ({"input_price_per_1k", "output_price_per_1k"} & body.model_fields_set):
                    updated = set_model_pricing(
                        conn,
                        org_id=actor[5],
                        model_id=model_id,
                        input_price_per_1k=body.input_price_per_1k,
                        output_price_per_1k=body.output_price_per_1k,
                    )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not updated:
                raise HTTPException(status_code=404, detail="model not found")
            record_event(
                conn,
                action="model.update",
                actor_id=actor[1],
                org_id=actor[5],
                target=model_id,
                detail={"fields": sorted(body.model_fields_set)},
            )
            return {"model_id": model_id, "updated": True}


__all__ = ["register_model_routes"]
