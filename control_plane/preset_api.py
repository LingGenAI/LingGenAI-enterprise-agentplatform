"""Admin + self-service routes for agent preset templates (V1.1 B2).

Admin surface (dashboard session + ``presets.manage``):

* ``GET/POST /presets``, ``POST /presets/{id}``, ``POST /presets/{id}/status`` —
  the org's preset library (system prompt, default model alias, skills, tools,
  optional quota-policy reference). Audited as ``preset.create/update/status``.
* ``POST /presets/{id}/assignments`` / ``POST /presets/{id}/assignments/remove``
  — bind a preset to a team or a user (one preset per target; re-assigning
  replaces). Audited as ``preset.assign`` / ``preset.unassign``.

Self-service surface (dashboard session or PAT via ``verify_gateway_token`` +
``agent.use``):

* ``GET /me/preset`` — the caller's effective preset resolved as own assignment
  first, then the nearest team up the team chain (disabled presets skipped),
  with ``resolved_from`` naming the source target. Returns
  ``{"preset": null, "resolved_from": null}`` when nothing applies.
"""

from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from .audit import record_event
from .context_catalog import get_mcp_server, get_source
from .database import Database
from .http_common import authenticated_user, bearer_token
from .presets import (
    AgentPreset,
    assign_preset,
    create_preset,
    list_assignments,
    list_presets,
    resolve_effective_preset,
    set_preset_status,
    unassign_preset,
    update_preset,
)
from .model_catalog import user_role_ids
from .rbac import has_permission
from .resource_grants import can_access, can_manage
from .tokens import verify_gateway_token


class PresetCreate(BaseModel):
    name: str
    description: str = ""
    system_prompt: str = ""
    model: str = ""
    skills: list[str] = []
    tools: list[str] = []
    context_sources: list[str] = []
    mcp_servers: list[str] = []
    quota_policy_id: str = ""


class PresetUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    system_prompt: str | None = None
    model: str | None = None
    skills: list[str] | None = None
    tools: list[str] | None = None
    context_sources: list[str] | None = None
    mcp_servers: list[str] | None = None
    quota_policy_id: str | None = None


class PresetStatus(BaseModel):
    status: str


class PresetAssignmentInput(BaseModel):
    target_type: str
    target_id: str


def _serialize_preset(preset: AgentPreset, assignments: list[dict] | None = None) -> dict:
    payload: dict = {
        "id": preset.id,
        "name": preset.name,
        "description": preset.description,
        "system_prompt": preset.system_prompt,
        "model": preset.model,
        "skills": list(preset.skills),
        "tools": list(preset.tools),
        "context_sources": list(preset.context_sources),
        "mcp_servers": list(preset.mcp_servers),
        "quota_policy_id": preset.quota_policy_id,
        "status": preset.status,
        "created_at": preset.created_at,
        "updated_at": preset.updated_at,
    }
    if assignments is not None:
        payload["assignments"] = assignments
    return payload


def register_preset_routes(application: FastAPI, database: Database) -> None:
    def _require_admin(conn, user_id: str) -> None:
        if not has_permission(conn, user_id, "presets.manage"):
            raise HTTPException(status_code=403, detail="presets.manage is required")

    def _require_manage(conn, user_id: str, org_id: str, preset_id: str) -> None:
        """Module permission or a delegated manage grant for this preset (V1.1 B8)."""
        if not can_manage(conn, org_id=org_id, resource_type="preset", resource_id=preset_id, actor_id=user_id):
            raise HTTPException(status_code=403, detail="presets.manage is required")

    def _gateway_actor(conn, authorization: str | None) -> tuple:
        row = verify_gateway_token(conn, bearer_token(authorization))
        if row is None:
            raise HTTPException(status_code=401, detail="unknown or expired token")
        if not has_permission(conn, row[1], "agent.use"):
            raise HTTPException(status_code=403, detail="agent.use is required")
        return row

    # -- admin: preset library ---------------------------------------------

    @application.get("/presets")
    def preset_inventory(
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require_admin(conn, actor[1])
            grouped: dict[str, list[dict]] = {}
            for assignment in list_assignments(conn, actor[5]):
                grouped.setdefault(assignment.preset_id, []).append(
                    {
                        "target_type": assignment.target_type,
                        "target_id": assignment.target_id,
                        "target_label": assignment.target_label,
                        "assigned_at": assignment.assigned_at,
                    }
                )
            return {
                "presets": [
                    _serialize_preset(preset, grouped.get(preset.id, []))
                    for preset in list_presets(conn, actor[5])
                ]
            }

    @application.post("/presets", status_code=201)
    def preset_create(
        body: PresetCreate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_admin(conn, actor[1])
            try:
                preset_id = create_preset(
                    conn,
                    org_id=actor[5],
                    name=body.name,
                    description=body.description,
                    system_prompt=body.system_prompt,
                    model=body.model,
                    skills=body.skills,
                    tools=body.tools,
                    context_sources=body.context_sources,
                    mcp_servers=body.mcp_servers,
                    quota_policy_id=body.quota_policy_id,
                    created_by=actor[1],
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            record_event(
                conn,
                action="preset.create",
                actor_id=actor[1],
                org_id=actor[5],
                target=preset_id,
                detail={"name": body.name, "model": body.model},
            )
            return {"preset_id": preset_id, "status": "active"}

    @application.post("/presets/{preset_id}")
    def preset_update(
        preset_id: str,
        body: PresetUpdate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], preset_id)
            try:
                updated = update_preset(
                    conn,
                    org_id=actor[5],
                    preset_id=preset_id,
                    name=body.name,
                    description=body.description,
                    system_prompt=body.system_prompt,
                    model=body.model,
                    skills=body.skills,
                    tools=body.tools,
                    context_sources=body.context_sources,
                    mcp_servers=body.mcp_servers,
                    quota_policy_id=body.quota_policy_id,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not updated:
                raise HTTPException(status_code=404, detail="preset not found")
            record_event(
                conn,
                action="preset.update",
                actor_id=actor[1],
                org_id=actor[5],
                target=preset_id,
                detail={"fields": sorted(body.model_fields_set)},
            )
            return {"preset_id": preset_id, "updated": True}

    @application.post("/presets/{preset_id}/status")
    def preset_update_status(
        preset_id: str,
        body: PresetStatus,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], preset_id)
            try:
                updated = set_preset_status(
                    conn, org_id=actor[5], preset_id=preset_id, status=body.status
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not updated:
                raise HTTPException(status_code=404, detail="preset not found")
            record_event(
                conn,
                action="preset.status",
                actor_id=actor[1],
                org_id=actor[5],
                target=preset_id,
                detail={"status": body.status},
            )
            return {"preset_id": preset_id, "status": body.status}

    # -- admin: assignments -------------------------------------------------

    @application.post("/presets/{preset_id}/assignments")
    def preset_assign(
        preset_id: str,
        body: PresetAssignmentInput,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], preset_id)
            try:
                assigned = assign_preset(
                    conn,
                    org_id=actor[5],
                    preset_id=preset_id,
                    target_type=body.target_type,
                    target_id=body.target_id,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not assigned:
                raise HTTPException(status_code=404, detail="preset not found")
            record_event(
                conn,
                action="preset.assign",
                actor_id=actor[1],
                org_id=actor[5],
                target=preset_id,
                detail={"target_type": body.target_type, "target_id": body.target_id},
            )
            return {
                "preset_id": preset_id,
                "target_type": body.target_type,
                "target_id": body.target_id,
                "assigned": True,
            }

    @application.post("/presets/{preset_id}/assignments/remove")
    def preset_unassign(
        preset_id: str,
        body: PresetAssignmentInput,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], preset_id)
            removed = unassign_preset(
                conn,
                org_id=actor[5],
                preset_id=preset_id,
                target_type=body.target_type,
                target_id=body.target_id,
            )
            if not removed:
                raise HTTPException(status_code=404, detail="assignment not found")
            record_event(
                conn,
                action="preset.unassign",
                actor_id=actor[1],
                org_id=actor[5],
                target=preset_id,
                detail={"target_type": body.target_type, "target_id": body.target_id},
            )
            return {
                "preset_id": preset_id,
                "target_type": body.target_type,
                "target_id": body.target_id,
                "removed": True,
            }

    # -- self-service: effective preset -------------------------------------

    @application.get("/me/preset")
    def my_preset(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn, conn:
            row = _gateway_actor(conn, authorization)
            effective = resolve_effective_preset(conn, row[5], row[1])
            if effective is None:
                return {"preset": None, "resolved_from": None}
            preset = effective.preset
            role_ids = user_role_ids(conn, row[1])
            resolved_sources: list[dict] = []
            for source_id in preset.context_sources:
                source = get_source(conn, row[5], source_id)
                if source is None or source.status != "active":
                    continue
                if not can_access(
                    conn,
                    org_id=row[5],
                    resource_type="context_source",
                    resource_id=source.id,
                    user_id=row[1],
                    role_ids=role_ids,
                    visible_roles=source.visible_roles,
                ):
                    continue
                resolved_sources.append({"id": source.id, "name": source.name, "kind": source.kind})
            resolved_mcp: list[dict] = []
            for server_id in preset.mcp_servers:
                server = get_mcp_server(conn, row[5], server_id)
                if server is None or server.status != "active":
                    continue
                if not can_access(
                    conn,
                    org_id=row[5],
                    resource_type="mcp_server",
                    resource_id=server.id,
                    user_id=row[1],
                    role_ids=role_ids,
                    visible_roles=server.visible_roles,
                ):
                    continue
                resolved_mcp.append(
                    {
                        "id": server.id,
                        "name": server.name,
                        "transport": server.transport,
                        "endpoint": server.endpoint,
                        "proxy_mode": server.proxy_mode,
                    }
                )
            return {
                "preset": {
                    "id": preset.id,
                    "name": preset.name,
                    "description": preset.description,
                    "system_prompt": preset.system_prompt,
                    "model": preset.model,
                    "skills": list(preset.skills),
                    "tools": list(preset.tools),
                    "context_sources": list(preset.context_sources),
                    "mcp_servers": list(preset.mcp_servers),
                    "quota_policy_id": preset.quota_policy_id,
                },
                "resolved_context_sources": resolved_sources,
                "resolved_mcp_servers": resolved_mcp,
                "resolved_from": {
                    "target_type": effective.target_type,
                    "target_id": effective.target_id,
                    "target_label": effective.target_label,
                },
            }


__all__ = ["register_preset_routes"]
