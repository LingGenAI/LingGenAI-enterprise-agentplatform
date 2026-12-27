"""Self-service routes: personal access tokens and personal model credentials (V1.1 B7).

Every authenticated employee manages their own gateway access here:

* ``GET/POST /pats`` and ``POST /pats/{id}/revoke`` — create a long-lived PAT
  (plaintext shown once) for a personal agent, list metadata, revoke it.
* ``GET/POST /me/credentials`` and ``POST /me/credentials/{id}/status`` — attach
  personal provider keys; the gateway checks the caller's personal key first and
  falls back to the org pool.

All routes require a dashboard session (``authenticated_user``): PATs themselves
are accepted only by the model gateway, never by management surfaces.
"""

from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from .audit import record_event
from .config import ControlPlaneConfig
from .credentials import (
    CredentialCipher,
    add_user_credential,
    list_user_credentials,
    set_user_credential_status,
)
from .database import Database
from .http_common import authenticated_user
from .rbac import has_permission
from .tokens import DEFAULT_TTL_DAYS, create_token, list_tokens, revoke_token


class TokenCreate(BaseModel):
    name: str
    expires_in_days: int = DEFAULT_TTL_DAYS


class UserCredentialCreate(BaseModel):
    provider: str
    label: str
    secret: str


class UserCredentialStatus(BaseModel):
    status: str


def _cipher(settings: ControlPlaneConfig) -> CredentialCipher:
    try:
        return CredentialCipher.from_config(settings.credential_encryption_key)
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def register_token_routes(
    application: FastAPI,
    database: Database,
    settings: ControlPlaneConfig,
) -> None:
    @application.get("/pats")
    def my_tokens(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            rows = list_tokens(conn, actor[1])
            return {
                "tokens": [
                    {
                        "id": row[0],
                        "name": row[1],
                        "scopes": row[2].split(","),
                        "expires_at": row[3],
                        "last_used_at": row[4],
                        "created_at": row[5],
                        "status": row[6],
                    }
                    for row in rows
                ]
            }

    @application.post("/pats", status_code=201)
    def create_my_token(
        body: TokenCreate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            if not has_permission(conn, actor[1], "agent.use"):
                raise HTTPException(status_code=403, detail="agent.use is required")
            try:
                issued = create_token(
                    conn,
                    user_id=actor[1],
                    org_id=actor[5],
                    name=body.name,
                    expires_in_days=body.expires_in_days,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            record_event(
                conn,
                action="pat.create",
                actor_id=actor[1],
                org_id=actor[5],
                target=issued.token_id,
                detail={
                    "name": issued.name,
                    "scopes": list(issued.scopes),
                    "expires_at": issued.expires_at.isoformat(),
                },
            )
            return {
                "id": issued.token_id,
                "token": issued.token,
                "name": issued.name,
                "scopes": list(issued.scopes),
                "expires_at": issued.expires_at.isoformat(),
            }

    @application.post("/pats/{token_id}/revoke")
    def revoke_my_token(
        token_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            if not revoke_token(conn, user_id=actor[1], token_id=token_id):
                raise HTTPException(status_code=404, detail="token not found or already revoked")
            record_event(
                conn,
                action="pat.revoke",
                actor_id=actor[1],
                org_id=actor[5],
                target=token_id,
            )
            return {"token_id": token_id, "status": "revoked"}

    @application.get("/me/credentials")
    def my_credentials(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            rows = list_user_credentials(conn, actor[1])
            return {
                "credentials": [
                    {
                        "id": row[0],
                        "label": row[1],
                        "provider": row[2],
                        "key_hint": row[3],
                        "status": row[4],
                        "use_count": row[5],
                        "last_used_at": row[6],
                    }
                    for row in rows
                ]
            }

    @application.post("/me/credentials", status_code=201)
    def add_my_credential(
        body: UserCredentialCreate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            cipher = _cipher(settings)
            try:
                credential_id = add_user_credential(
                    conn,
                    cipher,
                    user_id=actor[1],
                    org_id=actor[5],
                    provider=body.provider,
                    label=body.label,
                    secret=body.secret,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            record_event(
                conn,
                action="user_credential.create",
                actor_id=actor[1],
                org_id=actor[5],
                target=credential_id,
                detail={"provider": body.provider, "label": body.label},
            )
            return {"credential_id": credential_id, "status": "active"}

    @application.post("/me/credentials/{credential_id}/status")
    def my_credential_status(
        credential_id: str,
        body: UserCredentialStatus,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            try:
                changed = set_user_credential_status(
                    conn,
                    user_id=actor[1],
                    credential_id=credential_id,
                    status=body.status,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not changed:
                raise HTTPException(status_code=404, detail="credential not found")
            record_event(
                conn,
                action="user_credential.status",
                actor_id=actor[1],
                org_id=actor[5],
                target=credential_id,
                detail={"status": body.status},
            )
            return {"credential_id": credential_id, "status": body.status}


__all__ = ["register_token_routes"]
