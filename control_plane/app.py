"""FastAPI application factory and ASGI application for the control plane."""

import asyncio
import json
import logging
import sqlite3
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel

from .admin_api import register_admin_routes
from .auth import AuthError, AuthService
from .audit import events_csv, export_events, record_event, search_events, verify_chain
from .agent_activity import sweep_inactive_agents
from .bootstrap import ensure_initial_admin
from .config import PRODUCT_NAME, VERSION, ControlPlaneConfig
from .client_version_api import register_client_version_routes
from .context_api import register_context_routes
from .mcp_proxy import McpTransport
from .mcp_proxy_api import register_mcp_proxy_routes
from .mcp_server import register_mcp_server_routes
from .public_openapi import register_public_api_routes
from .resource_grant_api import register_resource_grant_routes
from .service_account_api import register_service_account_routes
from .database import Database
from .directory_api import register_directory_routes
from .device_api import register_device_routes
from .http_common import authenticated_user as _authenticated_user
from .http_common import bearer_token as _bearer_token
from .http_common import console_actor as _console_actor
from .license import LicenseError, LicenseService
from .managed_api import register_managed_routes
from .metrics import Metrics
from .me_bootstrap_api import register_me_bootstrap_routes
from .mfa_api import register_mfa_routes
from .model_api import register_model_routes
from .notifications_api import register_notification_routes
from .policy_api import register_policy_routes
from .preset_api import register_preset_routes
from .profiles import ProfileLifecycle
from .registry_api import register_registry_routes
from .skill_api import register_skill_routes
from .token_api import register_token_routes
from .model_gateway import (
    StreamOpener,
    SyncTransport,
    register_gateway_routes,
)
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
_trial_logger = logging.getLogger("control_plane.trial")
_access_logger = logging.getLogger("control_plane.access")


def _must_change_password(conn, user_id: str) -> bool:
    row = conn.execute(
        "SELECT must_change_password FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    return bool(row and row[0])


class LocalLoginRequest(BaseModel):
    org: str
    username: str
    password: str
    otp: str = ""


class UserKeyCreate(BaseModel):
    """W25: self-service API key issuance (TTL defaults to 30 days)."""

    name: str
    ttl_seconds: int = _KEY_DEFAULT_TTL


class LDAPLoginRequest(BaseModel):
    org: str = ""
    username: str
    password: str
    otp: str = ""


class PasswordChange(BaseModel):
    """W31: self-service password change (old proof + new secret)."""

    current_password: str
    new_password: str


def _health_payload(status: str, database_status: str) -> dict[str, object]:
    # No filesystem path: /health is reachable pre-auth and must not leak the
    # deployment layout.
    return {
        "status": status,
        "product": PRODUCT_NAME,
        "version": VERSION,
        "database": {"status": database_status},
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
            _trial_logger.info("expired %d trial account(s)", len(expired))
    except (sqlite3.Error, OSError, RuntimeError):
        _trial_logger.exception("trial expiry sweep failed; it will retry on the next interval")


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


def create_app(
    config: ControlPlaneConfig | None = None,
    *,
    gateway_transport: SyncTransport | None = None,
    gateway_stream_opener: StreamOpener | None = None,
    context_transport: SyncTransport | None = None,
    mcp_transport: McpTransport | None = None,
) -> FastAPI:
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
    application.state.metrics = Metrics()

    # 双前端（用户台/管理台）跨源调用控制面；Bearer 方案不使用 Cookie。
    # 默认（同源部署）不注入任何 CORS 头；跨源部署用 EAP_ALLOWED_ORIGINS 显式开名单。
    if settings.allowed_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.allowed_origins),
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type"],
        )

    # An expired license blocks every session-authenticated business API, not just fresh
    # logins/refreshes. Identity (/auth/me) and license read/activate stay reachable so the
    # operator can inspect and renew; login/refresh enforce the same gate in their handlers.
    @application.middleware("http")
    async def license_session_gate(request: Request, call_next):
        path = request.url.path
        exempt = (
            path == "/health"
            or path.startswith("/auth/")
            or path == "/license/status"
            or path == "/license/summary"
            or path == "/license/activate"
        )
        if not exempt:
            authorization = request.headers.get("authorization") or ""
            token = authorization.removeprefix("Bearer ").strip() if authorization.startswith("Bearer ") else ""
            if token:
                with database.connect() as conn:
                    if verify_session(conn, token) is not None:
                        try:
                            license_service.enforce_login(conn)
                        except LicenseError as exc:
                            return JSONResponse(
                                status_code=exc.status_code,
                                content={"detail": str(exc)},
                            )
        return await call_next(request)

    # A credential flagged must_change_password may log in and rotate its password,
    # but every business API stays closed until it does — the bootstrap handover
    # never becomes a durable shared secret.
    @application.middleware("http")
    async def password_change_gate(request: Request, call_next):
        path = request.url.path
        exempt = (
            path == "/health"
            or path.startswith("/auth/")
            or path.startswith("/license/")
            or path == "/metrics"
        )
        if not exempt:
            authorization = request.headers.get("authorization") or ""
            token = (
                authorization.removeprefix("Bearer ").strip()
                if authorization.startswith("Bearer ")
                else ""
            )
            if token:
                with database.connect() as conn:
                    row = verify_session(conn, token)
                    if row is not None and _must_change_password(conn, row[1]):
                        return JSONResponse(
                            status_code=403,
                            content={"detail": "必须先修改初始密码后才能使用管理台"},
                        )
        return await call_next(request)

    @application.middleware("http")
    async def observe_requests(request: Request, call_next):
        started = time.perf_counter()
        response = await call_next(request)
        route = request.scope.get("route")
        # 404s and pre-match failures have no route object; a fixed label keeps
        # the counter cardinality bounded no matter what paths are probed.
        pattern = getattr(route, "path", None) or "/unmatched"
        duration = time.perf_counter() - started
        application.state.metrics.observe(
            request.method, pattern, response.status_code, duration
        )
        _access_logger.info(
            json.dumps(
                {
                    "method": request.method,
                    "route": pattern,
                    "status": response.status_code,
                    "duration_ms": round(duration * 1000, 2),
                },
                ensure_ascii=False,
            )
        )
        return response

    register_admin_routes(application, database, settings)
    register_trial_routes(application, database, settings)
    register_runtime_routes(application, database, settings)
    register_directory_routes(application, database, settings)
    register_device_routes(application, database)
    register_registry_routes(application, database, settings)
    register_policy_routes(application, database, settings)
    register_managed_routes(application, database, settings)
    register_notification_routes(application, database, settings)
    register_model_routes(application, database)
    register_token_routes(application, database, settings)
    register_context_routes(application, database, settings, transport=context_transport)
    register_mcp_proxy_routes(application, database, settings, transport=mcp_transport)
    register_preset_routes(application, database)
    register_me_bootstrap_routes(application, database)
    register_skill_routes(application, database)
    register_mfa_routes(application, database, auth)
    register_client_version_routes(application, database)
    register_service_account_routes(application, database)
    register_public_api_routes(application)
    register_resource_grant_routes(application, database)
    register_mcp_server_routes(application, database, settings, transport=context_transport)
    register_gateway_routes(
        application,
        database,
        settings,
        license_service=license_service,
        transport=gateway_transport,
        stream_opener=gateway_stream_opener,
    )

    @application.get("/health", response_model=None)
    def health() -> JSONResponse:
        try:
            database.check()
        except sqlite3.Error:
            return JSONResponse(
                status_code=503,
                content=_health_payload("unavailable", "unavailable"),
            )
        return JSONResponse(content=_health_payload("ok", "ok"))

    if settings.metrics_enabled:
        @application.get("/metrics", response_model=None)
        def metrics_endpoint() -> PlainTextResponse:
            return PlainTextResponse(
                application.state.metrics.render(product=PRODUCT_NAME, version=VERSION),
                media_type="text/plain; version=0.0.4; charset=utf-8",
            )

    @application.post("/auth/local/login")
    def local_login(request: LocalLoginRequest) -> dict[str, object]:
        with database.connect() as conn, conn:
            try:
                issued = auth.local_login(
                    conn,
                    org=request.org,
                    username=request.username,
                    password=request.password,
                    otp=request.otp or None,
                )
            except (AuthError, LicenseError) as exc:
                raise _as_http_error(exc) from exc
            must_change = _must_change_password(conn, issued.user_id)
        payload = _session_payload(issued)
        payload["must_change_password"] = must_change
        return payload

    @application.get("/auth/methods")
    def auth_methods() -> dict[str, object]:
        """Which login methods are available (pre-auth, for the console's login form)."""

        return {
            "local_login_enabled": settings.local_login_enabled,
            "ldap": settings.ldap is not None,
            "oidc": settings.oidc is not None,
            "ldap_default_org": settings.ldap.default_org if settings.ldap else "",
        }

    @application.post("/auth/ldap/login")
    def ldap_login(request: LDAPLoginRequest) -> dict[str, object]:
        with database.connect() as conn, conn:
            try:
                issued = auth.ldap_login(
                    conn,
                    org=request.org,
                    username=request.username,
                    password=request.password,
                    otp=request.otp or None,
                )
            except (AuthError, LicenseError) as exc:
                raise _as_http_error(exc) from exc
            must_change = _must_change_password(conn, issued.user_id)
        payload = _session_payload(issued)
        payload["must_change_password"] = must_change
        return payload

    @application.post("/auth/password")
    def change_password(
        body: PasswordChange,
        authorization: str | None = Header(default=None),
    ) -> dict[str, bool]:
        """W31: self-service password change (session or `usr_` key).

        A session credential survives its own rotation (`keep_session_id`);
        a `usr_` API key has no session to keep, so rotation revokes them all.
        """

        with database.connect() as conn, conn:
            actor = _authenticated_user(conn, authorization)
            keep_session_id = None if actor[3] == "api_key" else actor[0]
            try:
                auth.change_password(
                    conn,
                    user_id=actor[1],
                    current_password=body.current_password,
                    new_password=body.new_password,
                    keep_session_id=keep_session_id,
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
            try:
                license_service.enforce_login(conn)
            except LicenseError as exc:
                raise _as_http_error(exc) from exc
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
                "must_change_password": _must_change_password(conn, row[1]),
                # Identity remains readable while expired so the desktop can explain why
                # the workspace is blocked and tell the operator what to renew.
                "license": license_service.summary(conn),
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
            actor = _console_actor(conn, authorization)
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

    @application.get("/audit/export")
    def audit_export_api(
        actor_id: str | None = None,
        org_id: str | None = None,
        action: str | None = None,
        start: str | None = None,
        end: str | None = None,
        max_rows: int = 1000,
        authorization: str | None = Header(default=None),
    ):
        """NDJSON audit export with the hash-chain fields (V1.2 C5).

        Rows follow insertion (chain) order — the same order ``verify_chain``
        walks — so an archived stream can be re-verified link by link. Accepts a
        dashboard session or a ``console.read`` service token whose account
        holds ``audit.view``.
        """

        if not 1 <= max_rows <= 10000:
            raise HTTPException(status_code=400, detail="max_rows must be between 1 and 10000")
        with database.connect() as conn, conn:
            actor = _console_actor(conn, authorization)
            if not has_permission(conn, actor[1], "audit.view"):
                raise HTTPException(status_code=403, detail="audit.view is required")
            target_org = org_id or actor[5]
            if target_org != actor[5] and "platform_admin" not in user_role_names(
                conn, actor[1]
            ):
                raise HTTPException(status_code=403, detail="cross-organization audit is platform-admin only")
            events = export_events(
                conn,
                actor_id=actor_id,
                org_id=target_org,
                action=action,
                start=start,
                end=end,
                max_rows=max_rows,
            )
            record_event(
                conn,
                action="audit.export",
                actor_id=actor[1],
                org_id=actor[5],
                target=target_org,
                detail={
                    "rows": len(events),
                    "action_filter": action,
                    "actor_filter": actor_id,
                    "start": start,
                    "end": end,
                },
            )
        lines = "\n".join(json.dumps(event, ensure_ascii=False) for event in events)
        body = (lines + "\n") if lines else ""
        return PlainTextResponse(
            body,
            media_type="application/x-ndjson; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="audit-events.ndjson"',
                "X-Audit-Export-Count": str(len(events)),
            },
        )

    @application.get("/audit/integrity")
    def audit_integrity_api(authorization: str | None = Header(default=None)):
        with database.connect() as conn, conn:
            actor = _console_actor(conn, authorization)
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
            return license_service.summary(conn)

    @application.get("/license/summary")
    def license_summary_api(authorization: str | None = Header(default=None)) -> dict:
        """The signed-in account's view of the license (non-secret, no management rights)."""
        with database.connect() as conn:
            _authenticated_user(conn, authorization)
            return license_service.summary(conn)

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
