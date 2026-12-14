"""FastAPI application factory and ASGI application for the control plane."""

import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .auth import AuthError, AuthService
from .config import PRODUCT_NAME, VERSION, ControlPlaneConfig
from .database import Database
from .rbac import user_role_names
from .sessions import refresh_session, revoke_session, verify_session


class LocalLoginRequest(BaseModel):
    org: str
    username: str
    password: str


def _health_payload(
    status: str,
    database_status: str,
    config: ControlPlaneConfig,
) -> dict[str, object]:
    return {
        "status": status,
        "product": PRODUCT_NAME,
        "version": VERSION,
        "database": {
            "status": database_status,
            "path": str(config.database_path),
        },
    }


def _session_payload(issued) -> dict[str, str]:
    return {
        "token": issued.token,
        "token_type": "bearer",
        "expires_at": issued.expires_at.isoformat(),
        "user_id": issued.user_id,
    }


def _bearer_token(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(status_code=401, detail="missing bearer token")
    return token


def _as_http_error(exc: AuthError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


def create_app(config: ControlPlaneConfig | None = None) -> FastAPI:
    """Build an application without opening the database until startup."""

    settings = ControlPlaneConfig() if config is None else config
    database = Database(settings.database_path)
    auth = AuthService(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        database.initialize()
        yield

    application = FastAPI(
        title=PRODUCT_NAME,
        version=VERSION,
        lifespan=lifespan,
    )
    application.state.control_plane_config = settings
    application.state.database = database
    application.state.auth = auth

    @application.get("/health", response_model=None)
    def health() -> JSONResponse:
        try:
            database.check()
        except sqlite3.Error:
            return JSONResponse(
                status_code=503,
                content=_health_payload("unavailable", "unavailable", settings),
            )
        return JSONResponse(content=_health_payload("ok", "ok", settings))

    @application.post("/auth/local/login")
    def local_login(request: LocalLoginRequest) -> dict[str, str]:
        with database.connect() as conn, conn:
            try:
                issued = auth.local_login(
                    conn,
                    org=request.org,
                    username=request.username,
                    password=request.password,
                )
            except AuthError as exc:
                raise _as_http_error(exc) from exc
            return _session_payload(issued)

    @application.get("/auth/oidc/login")
    def oidc_login() -> dict[str, str]:
        with database.connect() as conn, conn:
            try:
                url = auth.begin_oidc(conn)
            except AuthError as exc:
                raise _as_http_error(exc) from exc
            return {"authorization_url": url}

    @application.get("/auth/oidc/callback")
    def oidc_callback(code: str, state: str) -> dict[str, str]:
        with database.connect() as conn, conn:
            try:
                issued = auth.complete_oidc(conn, code=code, state=state)
            except AuthError as exc:
                raise _as_http_error(exc) from exc
            return _session_payload(issued)

    @application.post("/auth/logout")
    def logout(authorization: str | None = Header(default=None)) -> dict[str, bool]:
        token = _bearer_token(authorization)
        with database.connect() as conn, conn:
            if not revoke_session(conn, token):
                raise HTTPException(status_code=401, detail="unknown or expired session")
            return {"revoked": True}

    @application.post("/auth/refresh")
    def refresh(authorization: str | None = Header(default=None)) -> dict[str, str]:
        token = _bearer_token(authorization)
        with database.connect() as conn, conn:
            issued = refresh_session(
                conn,
                token,
                ttl_seconds=settings.session_ttl_seconds,
            )
            if issued is None:
                raise HTTPException(status_code=401, detail="unknown or expired session")
            return _session_payload(issued)

    @application.get("/auth/me")
    def me(authorization: str | None = Header(default=None)) -> dict[str, object]:
        token = _bearer_token(authorization)
        with database.connect() as conn:
            row = verify_session(conn, token)
            if row is None:
                raise HTTPException(status_code=401, detail="unknown or expired session")
            return {
                "session_id": row[0],
                "user_id": row[1],
                "idp": row[3],
                "org_id": row[5],
                "username": row[6],
                "roles": user_role_names(conn, row[1]),
            }

    return application


app = create_app()

__all__ = ["app", "create_app"]
