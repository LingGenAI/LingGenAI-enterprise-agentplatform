"""Client bootstrap bundle (V1.2 C4): one sync call for desktop / TUI / CLI clients.

Gateway surfaces in V1.1 each answer one question (``GET /me/preset``,
``GET /me/skills``, ``GET /v1/models``, ``GET /client-releases``); a client
starting a session had to call all of them. ``GET /me/bootstrap`` bundles them
for any caller accepted by ``verify_gateway_token`` (dashboard session, PAT or
service token with ``agent.use``):

* ``subject`` — principal id, name, org id, auth method and role ids;
* effective preset (same resolution as ``GET /me/preset``; the resolved lists
  are always present, empty when no preset applies);
* ``skills`` — effective skill packages, same items as ``GET /me/skills``;
* ``models`` — active ``kind=chat`` catalog entries the caller may call, using
  the gateway visibility rule (role visibility OR a grant) and without
  upstream URLs;
* ``client_version`` — the org's minimum supported version and the currently
  serving stable / canary release metadata (no device-based bucketing; devices
  evaluate their own target via ``POST /devices/heartbeat``).

Read-only apart from touching the token's ``last_used_at`` inside
``verify_gateway_token``.
"""

from __future__ import annotations

from fastapi import FastAPI, Header

from . import client_versions, skills as skill_store
from .database import Database
from .http_common import gateway_actor
from .model_catalog import is_visible_to, list_active_models, user_role_ids
from .preset_api import effective_preset_payload
from .resource_grants import has_grant


def _release_payload(release: client_versions.ClientRelease | None) -> dict | None:
    if release is None:
        return None
    return {
        "version": release.version,
        "notes": release.notes,
        "download_url": release.download_url,
        "sha256": release.sha256,
    }


def _serving_releases(
    conn, org_id: str
) -> tuple[client_versions.ClientRelease | None, client_versions.ClientRelease | None]:
    stable = canary = None
    for release in client_versions.list_releases(conn, org_id):
        if release.status == "active" and stable is None:
            stable = release
        elif release.status == "canary" and canary is None:
            canary = release
    return stable, canary


def register_me_bootstrap_routes(application: FastAPI, database: Database) -> None:
    @application.get("/me/bootstrap")
    def me_bootstrap(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn, conn:
            row = gateway_actor(conn, authorization, read=True)
            principal_id, org_id = row[1], row[5]
            role_ids = user_role_ids(conn, principal_id)
            preset_bundle = effective_preset_payload(conn, org_id, principal_id)
            skills = [
                {
                    "name": skill.name,
                    "description": skill.description,
                    "version": skill.version,
                    "sha256": skill.sha256,
                    "size_bytes": skill.size_bytes,
                    "source": skill.source,
                }
                for skill in skill_store.resolve_effective_skills(conn, org_id, principal_id)
            ]
            models = [
                {
                    "name": entry.name,
                    "display_name": entry.display_name,
                    "provider": entry.provider,
                    "upstream_model": entry.upstream_model,
                }
                for entry in list_active_models(conn, org_id)
                if entry.kind == "chat"
                and (
                    is_visible_to(entry, role_ids)
                    or has_grant(
                        conn,
                        org_id=org_id,
                        resource_type="model",
                        resource_id=entry.id,
                        user_id=principal_id,
                    )
                )
            ]
            stable, canary = _serving_releases(conn, org_id)
            minimum = client_versions.get_min_supported_version(conn, org_id)
            return {
                "subject": {
                    "id": principal_id,
                    "name": row[6],
                    "org_id": org_id,
                    "idp": row[3],
                    "role_ids": sorted(role_ids),
                },
                "preset": preset_bundle["preset"],
                "resolved_context_sources": preset_bundle.get("resolved_context_sources", []),
                "resolved_mcp_servers": preset_bundle.get("resolved_mcp_servers", []),
                "resolved_from": preset_bundle["resolved_from"],
                "skills": skills,
                "models": models,
                "client_version": {
                    "min_supported_version": minimum or None,
                    "stable": _release_payload(stable),
                    "canary": _release_payload(canary),
                },
            }


__all__ = ["register_me_bootstrap_routes"]
