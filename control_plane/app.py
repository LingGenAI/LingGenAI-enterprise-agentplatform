"""FastAPI application factory and ASGI application for the control plane."""

import asyncio
import logging
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel

from .admin_api import register_admin_routes
from .auth import AuthError, AuthService
from .audit import events_csv, record_event, search_events, verify_chain
from .agent_activity import sweep_inactive_agents
from .bootstrap import ensure_initial_admin
from .config import PRODUCT_NAME, VERSION, ControlPlaneConfig
from .database import Database
from .directory_api import register_directory_routes
from .device_api import register_device_routes
from .http_common import authenticated_user as _authenticated_user
from .http_common import bearer_token as _bearer_token
from .license import LicenseError, LicenseService
from .managed_api import register_managed_routes
from .notifications_api import register_notification_routes
from .policy_api import register_policy_routes
from .profiles import ProfileLifecycle
from .registry_api import register_registry_routes
from .quota import quota_status
from .rbac import has_permission, user_permissions, user_role_names
from .reports import report_csv, usage_report
from .sessions import (
    list_user_sessions,
    refresh_session,
    revoke_session,
    revoke_session_by_id,
    verify_session,
)
from .tenant_runtime_api import register_runtime_routes
from .trial import sweep_expired_trials, trial_info
from .trial_api import register_trial_routes
from .rate_limit import allow
from .user_keys import (
    DEFAULT_TTL_SECONDS as _KEY_DEFAULT_TTL,
    UserKeyError,
    issue_user_key,
    list_user_keys,
    revoke_user_key,
)

logger = logging.getLogger(__name__)


class LocalLoginRequest(BaseModel):
    org: str
    username: str
    password: str


class UserKeyCreate(BaseModel):
    """W25: self-service API key issuance (TTL defaults to 30 days)."""

    name: str
    ttl_seconds: int = _KEY_DEFAULT_TTL


class PasswordChange(BaseModel):
    """W31: self-service password change (old proof + new secret)."""

    current_password: str
    new_password: str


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


def _as_http_error(exc: AuthError | LicenseError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


def _report_response(report, fmt: str):
    if fmt == "csv":
        return PlainTextResponse(
            report_csv(report),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="usage-{report.scope}.csv"'},
        )
    if fmt != "json":
        raise HTTPException(status_code=400, detail="format must be json or csv")
    return asdict(report)


def _default_range(start: str | None, end: str | None) -> tuple[str, str]:
    today = datetime.now(UTC).date()
    return start or today.replace(day=1).isoformat(), end or today.isoformat()


def _sweep_trials_once(database: Database, lifecycle: ProfileLifecycle) -> None:
    """One expiry pass; each failure is logged and never kills the sweeper."""

    try:
        with database.connect() as conn, conn:
            expired = sweep_expired_trials(conn, lifecycle)
        if expired:
            logger.info("expired %d trial account(s)", len(expired))
    except (sqlite3.Error, OSError, RuntimeError):
        logger.exception("trial expiry sweep failed; it will retry on the next interval")


async def _trial_sweeper(
    database: Database, settings: ControlPlaneConfig, lifecycle: ProfileLifecycle
) -> None:
    """Close overdue trials at startup and then on a fixed interval."""

    while True:
        await asyncio.to_thread(_sweep_trials_once, database, lifecycle)
        await asyncio.sleep(settings.trial_sweep_interval_seconds)


def _sweep_agents_once(database: Database, settings: ControlPlaneConfig) -> None:
    """One inactivity pass; a failure never kills the loop (A2-2)."""

    try:
        with database.connect() as conn, conn:
            sweep_inactive_agents(
                conn,
                warn_days=settings.agent_inactive_warn_days,
                suspend_days=settings.agent_inactive_suspend_days,
            )
    except (sqlite3.Error, OSError, RuntimeError):
        logger.exception("agent inactivity sweep failed; it will retry on the next interval")


async def _agent_activity_sweeper(
    database: Database, settings: ControlPlaneConfig
) -> None:
    """Suspend stale agents at startup and then on a fixed interval."""

    while True:
        await asyncio.to_thread(_sweep_agents_once, database, settings)
        await asyncio.sleep(settings.agent_sweep_interval_seconds)


def create_app(config: ControlPlaneConfig | None = None) -> FastAPI:
    """Build an application without opening the database until startup."""

    settings = ControlPlaneConfig.from_env() if config is None else config
    database = Database(settings.database_path)
    license_key = (
        Path(settings.license_public_key_path).read_bytes()
        if settings.license_public_key_path and Path(settings.license_public_key_path).is_file()
        else None
    )
    license_service = LicenseService(license_key)
    auth = AuthService(settings, license_service=license_service)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        database.initialize()
        with database.connect() as conn, conn:
            ensure_initial_admin(conn)
        sweeper = asyncio.create_task(
            _trial_sweeper(database, settings, ProfileLifecycle())
        )
        agent_sweeper = asyncio.create_task(_agent_activity_sweeper(database, settings))
        try:
            yield
        finally:
            sweeper.cancel()
            agent_sweeper.cancel()
            try:
                await sweeper
                await agent_sweeper
            except asyncio.CancelledError:
                pass

    application = FastAPI(
        title=PRODUCT_NAME,
        version=VERSION,
        lifespan=lifespan,
    )
    application.state.control_plane_config = settings
    application.state.database = database
    application.state.auth = auth
    application.state.license = license_service

    # 双前端（用户台/管理台）跨源调用控制面；Bearer 方案不使用 Cookie。
    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_admin_routes(application, database, settings)
    register_directory_routes(application, database, settings)
    register_device_routes(application, database)
    register_trial_routes(application, database, settings)
    register_runtime_routes(application, database, settings)
    register_registry_routes(application, database, settings)
    register_policy_routes(application, database, settings)
    register_managed_routes(application, database, settings)
    register_notification_routes(application, database, settings)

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
            except (AuthError, LicenseError) as exc:
                raise _as_http_error(exc) from exc
            return _session_payload(issued)

    @application.post("/auth/password")
    def change_password(
        body: PasswordChange,
        authorization: str | None = Header(default=None),
    ) -> dict[str, bool]:
        """W31: self-service password change (session or `usr_` key)."""

        with database.connect() as conn, conn:
            actor = _authenticated_user(conn, authorization)
            try:
                auth.change_password(
                    conn,
                    user_id=actor[1],
                    current_password=body.current_password,
                    new_password=body.new_password,
                )
            except AuthError as exc:
                raise _as_http_error(exc) from exc
            return {"changed": True}

    @application.get("/auth/sessions")
    def my_sessions(
        authorization: str | None = Header(default=None),
    ) -> dict:
        """W33: the caller's own live sessions (ids only, never tokens)."""

        with database.connect() as conn:
            actor = _authenticated_user(conn, authorization)
            return {"sessions": list_user_sessions(conn, actor[1])}

    @application.post("/auth/sessions/{session_id}/revoke")
    def revoke_my_session(
        session_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        """W33: kick one of the caller's own sessions (immediate).

        Revoking the CURRENT session is allowed — it is a logout; the
        client reacts by routing to the login page. A session that belongs
        to somebody else is a 404, not a 403.
        """

        with database.connect() as conn, conn:
            actor = _authenticated_user(conn, authorization)
            revoked = revoke_session_by_id(conn, session_id, actor[1])
            if not revoked:
                raise HTTPException(
                    status_code=404, detail="session not found among your sessions"
                )
            return {"revoked": True}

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
            except (AuthError, LicenseError) as exc:
                raise _as_http_error(exc) from exc
            return _session_payload(issued)

    @application.post("/auth/logout")
    def logout(authorization: str | None = Header(default=None)) -> dict[str, bool]:
        token = _bearer_token(authorization)
        with database.connect() as conn, conn:
            row = verify_session(conn, token)
            if row is None:
                raise HTTPException(status_code=401, detail="unknown or expired session")
            revoke_session(conn, token)
            record_event(conn, action="auth.logout", actor_id=row[1], org_id=row[5])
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
        with database.connect() as conn:
            # Sessions and user API keys (W25) answer alike here — the row
            # shape is shared, only the idp marker differs.
            row = _authenticated_user(conn, authorization)
            return {
                "session_id": row[0],
                "user_id": row[1],
                "idp": row[3],
                "org_id": row[5],
                "username": row[6],
                "roles": user_role_names(conn, row[1]),
                "permissions": sorted(user_permissions(conn, row[1])),
                "trial": trial_info(conn, row[1]),
            }

    @application.post("/auth/keys", status_code=201)
    def issue_key_api(
        body: UserKeyCreate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        """Issue a self-service API key (W25). The plaintext appears once."""

        with database.connect() as conn, conn:
            actor = _authenticated_user(conn, authorization)
            # W36: issuance quota per actor — same guard as agent tokens.
            if not allow(f"issue-key:{actor[1]}"):
                raise HTTPException(
                    status_code=429,
                    detail="too many keys issued; retry in about a minute",
                )
            try:
                issued = issue_user_key(
                    conn,
                    org_id=actor[5],
                    user_id=actor[1],
                    name=body.name,
                    ttl_seconds=body.ttl_seconds,
                )
            except UserKeyError as exc:
                raise HTTPException(
                    status_code=exc.status_code, detail=str(exc)
                ) from exc
            return {
                "id": issued.key_id,
                "name": issued.name,
                "token": issued.token,  # the ONLY plaintext copy
                "expires_at": issued.expires_at.isoformat(),
            }

    @application.get("/auth/keys")
    def list_keys_api(
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = _authenticated_user(conn, authorization)
            return {"keys": list_user_keys(conn, org_id=actor[5], user_id=actor[1])}

    @application.post("/auth/keys/{key_id}/revoke")
    def revoke_key_api(
        key_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = _authenticated_user(conn, authorization)
            revoked = revoke_user_key(
                conn, org_id=actor[5], user_id=actor[1], key_id=key_id
            )
            if not revoked:
                raise HTTPException(
                    status_code=404, detail="key not found or already revoked"
                )
            return {"revoked": True}

    @application.get("/usage/report")
    def usage_report_api(
        scope: str = "user",
        start: str | None = None,
        end: str | None = None,
        org_id: str | None = None,
        format: str = "json",
        authorization: str | None = Header(default=None),
    ):
        with database.connect() as conn:
            actor = _authenticated_user(conn, authorization)
            if not has_permission(conn, actor[1], "quota.manage"):
                raise HTTPException(status_code=403, detail="quota.manage is required")
            target_org = org_id or actor[5]
            if target_org != actor[5] and "platform_admin" not in user_role_names(
                conn, actor[1]
            ):
                raise HTTPException(status_code=403, detail="cross-organization reports are platform-admin only")
            start_day, end_day = _default_range(start, end)
            try:
                report = usage_report(
                    conn,
                    scope=scope,
                    start=start_day,
                    end=end_day,
                    org_id=target_org,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _report_response(report, format)

    @application.get("/usage/me")
    def usage_me_api(
        start: str | None = None,
        end: str | None = None,
        format: str = "json",
        authorization: str | None = Header(default=None),
    ):
        with database.connect() as conn:
            actor = _authenticated_user(conn, authorization)
            start_day, end_day = _default_range(start, end)
            try:
                report = usage_report(
                    conn,
                    scope="user",
                    start=start_day,
                    end=end_day,
                    org_id=actor[5],
                    user_id=actor[1],
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _report_response(report, format)

    @application.get("/audit/search")
    def audit_search_api(
        actor_id: str | None = None,
        org_id: str | None = None,
        action: str | None = None,
        start: str | None = None,
        end: str | None = None,
        initiator_type: str | None = None,
        agent_id: str | None = None,
        format: str = "json",
        authorization: str | None = Header(default=None),
    ):
        with database.connect() as conn:
            actor = _authenticated_user(conn, authorization)
            if not has_permission(conn, actor[1], "audit.view"):
                raise HTTPException(status_code=403, detail="audit.view is required")
            target_org = org_id or actor[5]
            if target_org != actor[5] and "platform_admin" not in user_role_names(
                conn, actor[1]
            ):
                raise HTTPException(status_code=403, detail="cross-organization audit is platform-admin only")
            events = search_events(
                conn,
                actor_id=actor_id,
                org_id=target_org,
                action=action,
                start=start,
                end=end,
                initiator_type=initiator_type,
                agent_id=agent_id,
            )
        if format == "csv":
            return PlainTextResponse(
                events_csv(events),
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": 'attachment; filename="audit-events.csv"'},
            )
        if format != "json":
            raise HTTPException(status_code=400, detail="format must be json or csv")
        return {"events": events, "count": len(events)}

    @application.get("/audit/integrity")
    def audit_integrity_api(authorization: str | None = Header(default=None)):
        with database.connect() as conn, conn:
            actor = _authenticated_user(conn, authorization)
            if not has_permission(conn, actor[1], "audit.view"):
                raise HTTPException(status_code=403, detail="audit.view is required")
            result = verify_chain(conn)
            if not result.ok:
                record_event(
                    conn,
                    action="audit.integrity_failed",
                    actor_id=actor[1],
                    org_id=actor[5],
                    target=result.broken_event_id,
                )
        return {
            "ok": result.ok,
            "checked": result.checked,
            "broken_event_id": result.broken_event_id,
        }

    @application.get("/quota/me")
    def quota_me_api(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn:
            actor = _authenticated_user(conn, authorization)
            return quota_status(conn, actor[1])

    @application.get("/license/status")
    def license_status_api(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn, conn:
            actor = _authenticated_user(conn, authorization)
            if not has_permission(conn, actor[1], "license.manage"):
                raise HTTPException(status_code=403, detail="license.manage is required")
            return asdict(license_service.status(conn))

    @application.post("/license/activate")
    def license_activate_api(
        payload: dict,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = _authenticated_user(conn, authorization)
            if not has_permission(conn, actor[1], "license.manage"):
                raise HTTPException(status_code=403, detail="license.manage is required")
            try:
                document = license_service.activate(conn, payload)
            except LicenseError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            return {"serial_no": document.serial_no, "seats": document.seats}

    return application


app = create_app()

__all__ = ["app", "create_app"]
