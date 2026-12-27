"""Device Access HTTP surface (R11.4): pair, list, revoke, pull task cards."""

from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from . import client_versions
from .database import Database
from .devices import (
    DeviceError,
    create_pairing_code,
    device_for_token,
    fetch_tasks,
    list_devices,
    pair_device,
    revoke_device,
)
from .http_common import authenticated_user


class PairRequest(BaseModel):
    code: str
    name: str
    platform: str


class HeartbeatRequest(BaseModel):
    version: str


def register_device_routes(application: FastAPI, database: Database) -> None:
    @application.post("/devices/pairing")
    def create_pairing(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            session = create_pairing_code(conn, actor[1])
            return {"code": session.code, "expires_at": session.expires_at}

    @application.post("/devices/pair")
    def pair(body: PairRequest) -> dict:
        with database.connect() as conn, conn:
            try:
                device_id, token = pair_device(
                    conn, code=body.code, name=body.name, platform=body.platform
                )
            except DeviceError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            return {"device_id": device_id, "device_token": token}

    @application.get("/devices")
    def devices(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            rows = list_devices(conn, actor[1])
            return {
                "devices": [
                    {
                        "id": r[0], "name": r[1], "platform": r[2],
                        "status": r[3], "paired_at": r[4], "last_seen_at": r[5],
                    }
                    for r in rows
                ]
            }

    @application.post("/devices/{device_id}/revoke")
    def revoke(device_id: str, authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            try:
                revoke_device(conn, actor[1], device_id)
            except DeviceError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            return {"status": "revoked"}

    @application.post("/devices/heartbeat")
    def heartbeat(body: HeartbeatRequest, authorization: str | None = Header(default=None)) -> dict:
        """Device reports its client version; returns the rollout decision (B6)."""

        token = (authorization or "").removeprefix("Bearer ").strip()
        if not token:
            raise HTTPException(status_code=401, detail="missing device token")
        with database.connect() as conn, conn:
            try:
                device = device_for_token(conn, token)
                evaluation = client_versions.record_device_version(
                    conn, org_id=device[2], device_id=device[0], version=body.version
                )
            except DeviceError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            except client_versions.VersionError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            return {"device_id": device[0], **evaluation}

    @application.post("/devices/tasks/pull")
    def pull_tasks(authorization: str | None = Header(default=None)) -> dict:
        token = (authorization or "").removeprefix("Bearer ").strip()
        if not token:
            raise HTTPException(status_code=401, detail="missing device token")
        with database.connect() as conn, conn:
            try:
                tasks = fetch_tasks(conn, token)
            except DeviceError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            return {"tasks": tasks}


__all__ = ["register_device_routes"]
