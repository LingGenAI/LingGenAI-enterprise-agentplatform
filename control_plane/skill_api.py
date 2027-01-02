"""Admin + gateway routes for the org skill-package library (V1.1 B3).

Admin surface (dashboard session + ``skills.manage``):

* ``GET /skills`` — the org library: each package with its current version,
  version history, bindings (presets referencing the skill by name, users
  directly bound) and the ``pending`` names presets reference that have not
  been uploaded yet.
* ``POST /skills`` — upload a skill ZIP as the raw request body
  (``Content-Type: application/zip``; optional ``name`` / ``version`` /
  ``description`` query overrides). A new name creates a package; an existing
  name adds an immutable version and makes it current. Audited ``skill.upload``.
* ``POST /skills/{id}/version`` — roll the current version to an existing one.
* ``POST /skills/{id}/status`` — ``active`` / ``disabled``.
* ``POST /skills/{id}/bindings`` / ``.../bindings/remove`` — bind to a ``user``
  (``skill_assignments`` row) or a ``preset`` (appends/removes the skill name in
  ``presets.skills``). Audited ``skill.bind`` / ``skill.unbind``.

Gateway surface (dashboard session or PAT, ``agent.use``):

* ``GET /me/skills`` — the caller's *effective* skills: active packages named
  by their effective preset plus directly bound ones, each with version, sha256
  and size for the desktop to sync.
* ``GET /me/skills/{name}/download`` — the current version's ZIP with
  ``X-Skill-Version`` / ``X-Skill-Sha256`` headers; 404 whenever the skill is
  not in the caller's effective set (disabled or unbound is invisible).
"""

from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel

from . import skills as skill_store
from .audit import record_event
from .database import Database
from .http_common import authenticated_user, gateway_actor
from .rbac import has_permission
from .resource_grants import can_manage


class SkillStatusInput(BaseModel):
    status: str


class SkillVersionSwitch(BaseModel):
    version_id: str


class SkillBindingInput(BaseModel):
    target_type: str
    target_id: str


def _serialize_version(version: skill_store.SkillVersion, current_version_id: str) -> dict:
    return {
        "id": version.id,
        "version": version.version,
        "sha256": version.sha256,
        "size_bytes": version.size_bytes,
        "file_count": version.file_count,
        "created_at": version.created_at,
        "is_current": version.id == current_version_id,
    }


def register_skill_routes(application: FastAPI, database: Database) -> None:
    def _require_admin(conn, user_id: str) -> None:
        if not has_permission(conn, user_id, "skills.manage"):
            raise HTTPException(status_code=403, detail="skills.manage is required")

    def _require_manage(conn, user_id: str, org_id: str, skill_id: str) -> None:
        """Module permission or a delegated manage grant for this skill (V1.1 B8)."""
        if not can_manage(conn, org_id=org_id, resource_type="skill", resource_id=skill_id, actor_id=user_id):
            raise HTTPException(status_code=403, detail="skills.manage is required")

    # -- admin: skill library ------------------------------------------------

    @application.get("/skills")
    def skill_inventory(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require_admin(conn, actor[1])
            org_id = actor[5]
            bindings = skill_store.skill_bindings(conn, org_id)
            items: list[dict] = []
            for package in skill_store.list_packages(conn, org_id):
                versions = skill_store.list_versions(conn, package.id)
                current = next(
                    (v for v in versions if v.id == package.current_version_id), None
                )
                items.append(
                    {
                        "id": package.id,
                        "name": package.name,
                        "description": package.description,
                        "status": package.status,
                        "current_version": (
                            None
                            if current is None
                            else _serialize_version(current, package.current_version_id)
                        ),
                        "versions": [
                            _serialize_version(version, package.current_version_id)
                            for version in versions
                        ],
                        "bindings": bindings.get(
                            package.id, {"presets": [], "users": []}
                        ),
                        "created_at": package.created_at,
                        "updated_at": package.updated_at,
                    }
                )
            return {
                "skills": items,
                "pending": skill_store.pending_preset_skill_names(conn, org_id),
            }

    @application.post("/skills", status_code=201)
    async def skill_upload(
        request: Request,
        name: str | None = None,
        version: str | None = None,
        description: str | None = None,
        authorization: str | None = Header(default=None),
    ) -> dict:
        content_length = request.headers.get("content-length")
        if (
            content_length
            and content_length.isdigit()
            and int(content_length) > skill_store.MAX_ARCHIVE_BYTES
        ):
            raise HTTPException(status_code=413, detail="skill archive exceeds 2 MiB")
        body = await request.body()
        if len(body) > skill_store.MAX_ARCHIVE_BYTES:
            raise HTTPException(status_code=413, detail="skill archive exceeds 2 MiB")
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_admin(conn, actor[1])
            try:
                package, version_row, created_package = skill_store.upload_skill(
                    conn,
                    org_id=actor[5],
                    data=body,
                    name_override=name,
                    version_override=version,
                    description_override=description,
                    created_by=actor[1],
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            record_event(
                conn,
                action="skill.upload",
                actor_id=actor[1],
                org_id=actor[5],
                target=package.id,
                detail={
                    "name": package.name,
                    "version": version_row.version,
                    "sha256": version_row.sha256,
                    "size_bytes": version_row.size_bytes,
                    "file_count": version_row.file_count,
                },
            )
            return {
                "skill_id": package.id,
                "name": package.name,
                "version": version_row.version,
                "version_id": version_row.id,
                "sha256": version_row.sha256,
                "size_bytes": version_row.size_bytes,
                "file_count": version_row.file_count,
                "created": created_package,
            }

    @application.post("/skills/{skill_id}/version")
    def skill_switch_version(
        skill_id: str,
        body: SkillVersionSwitch,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], skill_id)
            switched = skill_store.switch_current_version(
                conn, org_id=actor[5], skill_id=skill_id, version_id=body.version_id
            )
            if not switched:
                raise HTTPException(status_code=404, detail="skill or version not found")
            record_event(
                conn,
                action="skill.version",
                actor_id=actor[1],
                org_id=actor[5],
                target=skill_id,
                detail={"version_id": body.version_id},
            )
            return {"skill_id": skill_id, "version_id": body.version_id, "switched": True}

    @application.post("/skills/{skill_id}/status")
    def skill_update_status(
        skill_id: str,
        body: SkillStatusInput,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], skill_id)
            try:
                updated = skill_store.set_skill_status(
                    conn, org_id=actor[5], skill_id=skill_id, status=body.status
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not updated:
                raise HTTPException(status_code=404, detail="skill not found")
            record_event(
                conn,
                action="skill.status",
                actor_id=actor[1],
                org_id=actor[5],
                target=skill_id,
                detail={"status": body.status},
            )
            return {"skill_id": skill_id, "status": body.status}

    # -- admin: bindings ------------------------------------------------------

    @application.post("/skills/{skill_id}/bindings")
    def skill_bind(
        skill_id: str,
        body: SkillBindingInput,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], skill_id)
            org_id = actor[5]
            package = skill_store.get_package(conn, org_id, skill_id)
            if package is None:
                raise HTTPException(status_code=404, detail="skill not found")
            if body.target_type == "user":
                try:
                    bound = skill_store.assign_skill_to_user(
                        conn, org_id=org_id, skill_id=skill_id, user_id=body.target_id
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
                if not bound:
                    raise HTTPException(status_code=404, detail="skill not found")
            elif body.target_type == "preset":
                bound = skill_store.bind_skill_to_preset(
                    conn, org_id=org_id, package=package, preset_id=body.target_id
                )
                if not bound:
                    raise HTTPException(
                        status_code=400, detail="preset not found in this organization"
                    )
            else:
                raise HTTPException(
                    status_code=400,
                    detail=f"target_type must be one of {skill_store.TARGET_TYPES}",
                )
            record_event(
                conn,
                action="skill.bind",
                actor_id=actor[1],
                org_id=org_id,
                target=skill_id,
                detail={
                    "name": package.name,
                    "target_type": body.target_type,
                    "target_id": body.target_id,
                },
            )
            return {
                "skill_id": skill_id,
                "name": package.name,
                "target_type": body.target_type,
                "target_id": body.target_id,
                "bound": True,
            }

    @application.post("/skills/{skill_id}/bindings/remove")
    def skill_unbind(
        skill_id: str,
        body: SkillBindingInput,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_manage(conn, actor[1], actor[5], skill_id)
            org_id = actor[5]
            package = skill_store.get_package(conn, org_id, skill_id)
            if package is None:
                raise HTTPException(status_code=404, detail="skill not found")
            if body.target_type == "user":
                removed = skill_store.unassign_skill_from_user(
                    conn, org_id=org_id, skill_id=skill_id, user_id=body.target_id
                )
            elif body.target_type == "preset":
                removed = skill_store.unbind_skill_from_preset(
                    conn, org_id=org_id, package=package, preset_id=body.target_id
                )
            else:
                raise HTTPException(
                    status_code=400,
                    detail=f"target_type must be one of {skill_store.TARGET_TYPES}",
                )
            if not removed:
                raise HTTPException(status_code=404, detail="binding not found")
            record_event(
                conn,
                action="skill.unbind",
                actor_id=actor[1],
                org_id=org_id,
                target=skill_id,
                detail={
                    "name": package.name,
                    "target_type": body.target_type,
                    "target_id": body.target_id,
                },
            )
            return {
                "skill_id": skill_id,
                "name": package.name,
                "target_type": body.target_type,
                "target_id": body.target_id,
                "removed": True,
            }

    # -- gateway: effective skills + download --------------------------------

    @application.get("/me/skills")
    def my_skills(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn:
            row = gateway_actor(conn, authorization, read=True)
            effective = skill_store.resolve_effective_skills(conn, row[5], row[1])
            return {
                "skills": [
                    {
                        "name": skill.name,
                        "description": skill.description,
                        "version": skill.version,
                        "sha256": skill.sha256,
                        "size_bytes": skill.size_bytes,
                        "source": skill.source,
                    }
                    for skill in effective
                ]
            }

    @application.get("/me/skills/{skill_name}/download")
    def my_skill_download(
        skill_name: str, authorization: str | None = Header(default=None)
    ) -> Response:
        with database.connect() as conn:
            row = gateway_actor(conn, authorization, read=True)
            found = skill_store.effective_skill_archive(conn, row[5], row[1], skill_name)
            if found is None:
                raise HTTPException(status_code=404, detail="skill not found")
            skill, archive = found
        return Response(
            content=archive,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{skill.name}-{skill.version}.zip"',
                "X-Skill-Version": skill.version,
                "X-Skill-Sha256": skill.sha256,
            },
        )


__all__ = ["register_skill_routes"]
