"""Managed-settings routes (Track A A3-2 v1: org-level credential limits).

Read shows the effective limits plus the hard default; write tightens them.
Both require ``policy.manage`` — org admins already hold it. The org scope is
the caller's own organization; there is no cross-org surface.
"""

from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from .audit import record_event
from .config import ControlPlaneConfig
from .database import Database
from .http_common import authenticated_user
from .managed import (
    HARD_MAX_TTL_SECONDS,
    ManagedSettingsError,
    get_managed_settings,
    upsert_managed_settings,
)
from .rbac import has_permission

__all__ = ["register_managed_routes"]


class ManagedSettingsBody(BaseModel):
    agent_token_max_ttl: int | None = None
    delegation_max_ttl: int | None = None
    locked_tools: list[str] | None = None
    max_runtime_mode: str | None = None


def register_managed_routes(
    application: FastAPI,
    database: Database,
    settings: ControlPlaneConfig,
) -> None:
    del settings  # limits live in the database, per organization

    @application.get("/managed-settings")
    def get_managed_api(
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            if not has_permission(conn, actor[1], "policy.manage"):
                raise HTTPException(status_code=403, detail="policy.manage is required")
            return {
                **get_managed_settings(conn, actor[5]),
                "defaults": {
                    "agent_token_max_ttl": HARD_MAX_TTL_SECONDS,
                    "delegation_max_ttl": HARD_MAX_TTL_SECONDS,
                },
            }

    @application.put("/managed-settings")
    def put_managed_api(
        body: ManagedSettingsBody,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            if not has_permission(conn, actor[1], "policy.manage"):
                raise HTTPException(status_code=403, detail="policy.manage is required")
            try:
                effective = upsert_managed_settings(
                    conn,
                    org_id=actor[5],
                    actor_id=actor[1],
                    agent_token_max_ttl=body.agent_token_max_ttl,
                    delegation_max_ttl=body.delegation_max_ttl,
                    locked_tools=body.locked_tools,
                    max_runtime_mode=body.max_runtime_mode,
                )
            except ManagedSettingsError as exc:
                raise HTTPException(
                    status_code=exc.status_code, detail=str(exc)
                ) from exc
            return effective
