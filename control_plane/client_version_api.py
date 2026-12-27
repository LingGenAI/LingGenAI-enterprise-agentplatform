"""Admin routes for client release governance (V1.1 B6).

All routes require a dashboard session with ``clients.manage``:

* ``GET /client-releases`` — the org's releases (newest version first), the
  minimum-version policy and the device version dashboard (active devices
  grouped by reported client version, with below-minimum counts).
* ``POST /client-releases`` — register a draft release
  (``{"version","notes","download_url","sha256"}``); unique numeric version per org.
* ``POST /client-releases/{id}`` — edit notes / download_url / sha256.
* ``POST /client-releases/{id}/status`` — ``{"status","canary_percent"}``:
  ``active`` (stable; retires the previous active one), ``canary`` (needs 1..99
  percent; retires the previous canary), ``retired`` or ``draft``. Activating an
  older release again is the rollback.
* ``POST /client-version-policy`` — ``{"min_supported_version"}`` (empty clears):
  devices below it are blocked on device task pulls until they report a
  supported version.

Device-side surfaces live in ``device_api`` (``POST /devices/heartbeat``).
Audit actions: ``client_release.create/update/status``, ``client_release.policy``.
"""

from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from . import client_versions
from .audit import record_event
from .database import Database
from .http_common import authenticated_user
from .rbac import has_permission


class ReleaseCreateInput(BaseModel):
    version: str
    notes: str = ""
    download_url: str = ""
    sha256: str = ""


class ReleaseUpdateInput(BaseModel):
    notes: str | None = None
    download_url: str | None = None
    sha256: str | None = None


class ReleaseStatusInput(BaseModel):
    status: str
    canary_percent: int | None = None


class PolicyInput(BaseModel):
    min_supported_version: str


def _serialize(release: client_versions.ClientRelease) -> dict:
    return {
        "id": release.id,
        "version": release.version,
        "status": release.status,
        "canary_percent": release.canary_percent,
        "notes": release.notes,
        "download_url": release.download_url,
        "sha256": release.sha256,
        "created_at": release.created_at,
        "updated_at": release.updated_at,
    }


def register_client_version_routes(application: FastAPI, database: Database) -> None:
    def _require_admin(conn, user_id: str) -> None:
        if not has_permission(conn, user_id, "clients.manage"):
            raise HTTPException(status_code=403, detail="clients.manage is required")

    @application.get("/client-releases")
    def client_release_inventory(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require_admin(conn, actor[1])
            org_id = actor[5]
            return {
                "releases": [
                    _serialize(release)
                    for release in client_versions.list_releases(conn, org_id)
                ],
                "policy": {
                    "min_supported_version": client_versions.get_min_supported_version(
                        conn, org_id
                    )
                },
                "summary": client_versions.version_summary(conn, org_id),
            }

    @application.post("/client-releases", status_code=201)
    def client_release_create(
        body: ReleaseCreateInput, authorization: str | None = Header(default=None)
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_admin(conn, actor[1])
            try:
                release = client_versions.create_release(
                    conn,
                    org_id=actor[5],
                    version=body.version,
                    notes=body.notes,
                    download_url=body.download_url,
                    sha256=body.sha256,
                )
            except client_versions.VersionError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            record_event(
                conn,
                action="client_release.create",
                actor_id=actor[1],
                org_id=actor[5],
                target=release.id,
                detail={"version": release.version},
            )
            return {"release": _serialize(release)}

    @application.post("/client-releases/{release_id}")
    def client_release_update(
        release_id: str,
        body: ReleaseUpdateInput,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_admin(conn, actor[1])
            try:
                updated = client_versions.update_release(
                    conn,
                    org_id=actor[5],
                    release_id=release_id,
                    notes=body.notes,
                    download_url=body.download_url,
                    sha256=body.sha256,
                )
            except client_versions.VersionError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            if updated is None:
                raise HTTPException(status_code=404, detail="release not found")
            record_event(
                conn,
                action="client_release.update",
                actor_id=actor[1],
                org_id=actor[5],
                target=release_id,
                detail={"version": updated.version},
            )
            return {"release": _serialize(updated)}

    @application.post("/client-releases/{release_id}/status")
    def client_release_status(
        release_id: str,
        body: ReleaseStatusInput,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_admin(conn, actor[1])
            try:
                result = client_versions.set_release_status(
                    conn,
                    org_id=actor[5],
                    release_id=release_id,
                    status=body.status,
                    canary_percent=body.canary_percent,
                )
            except client_versions.VersionError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            if result is None:
                raise HTTPException(status_code=404, detail="release not found")
            updated, demoted = result
            demoted_versions = [item.version for item in demoted]
            record_event(
                conn,
                action="client_release.status",
                actor_id=actor[1],
                org_id=actor[5],
                target=release_id,
                detail={
                    "version": updated.version,
                    "status": updated.status,
                    "canary_percent": updated.canary_percent,
                    "demoted": demoted_versions,
                },
            )
            return {
                "release": _serialize(updated),
                "demoted": demoted_versions,
            }

    @application.post("/client-version-policy")
    def client_version_policy_update(
        body: PolicyInput, authorization: str | None = Header(default=None)
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require_admin(conn, actor[1])
            try:
                value = client_versions.set_min_supported_version(
                    conn, org_id=actor[5], version=body.min_supported_version
                )
            except client_versions.VersionError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            record_event(
                conn,
                action="client_release.policy",
                actor_id=actor[1],
                org_id=actor[5],
                detail={"min_supported_version": value},
            )
            return {"min_supported_version": value}


__all__ = ["register_client_version_routes"]
