"""Authentication service: local fallback login and OIDC SSO with JIT (R4).

Local passwords are checked with the slow-hash verifier; SSO users are
provisioned just-in-time through ``ProfileLifecycle`` so a first login already
owns an isolated Hermes Profile. Organizations are never auto-created from
claims — the org mapping must point at an existing, active organization.
"""

from __future__ import annotations

import secrets
import sqlite3
from datetime import UTC, datetime, timedelta

import jwt

from .config import ControlPlaneConfig, OIDCConfig
from .audit import record_event
from .license import LicenseService
from .oidc import (
    HttpGet,
    HttpPost,
    MappedIdentity,
    authorization_url,
    decode_id_token,
    exchange_code,
    map_claims,
    urllib_get,
    urllib_post,
)
from .profiles import ProfileLifecycle
from .rbac import assign_role
from .security import hash_password, verify_password
from .sessions import IssuedSession, issue_session

_OIDC_REQUEST_TTL = timedelta(minutes=10)


def _record_login_failure(
    conn: sqlite3.Connection, *, org: str, username: str, now: datetime
) -> None:
    """Append one failure row and drop rows older than a day (the lockout window is minutes)."""

    conn.execute(
        "INSERT INTO login_failures (org_name, username, attempted_at) VALUES (?, ?, ?)",
        (org, username, now.isoformat()),
    )
    conn.execute(
        "DELETE FROM login_failures WHERE attempted_at < ?",
        ((now - timedelta(days=1)).isoformat(),),
    )


def _recent_login_failures(
    conn: sqlite3.Connection,
    *,
    org: str,
    username: str,
    window_seconds: int,
    now: datetime,
) -> int:
    since = (now - timedelta(seconds=window_seconds)).isoformat()
    return conn.execute(
        """
        SELECT COUNT(*) FROM login_failures
        WHERE org_name = ? AND username = ? AND attempted_at >= ?
        """,
        (org, username, since),
    ).fetchone()[0]


def _clear_login_failures(conn: sqlite3.Connection, *, org: str, username: str) -> None:
    conn.execute(
        "DELETE FROM login_failures WHERE org_name = ? AND username = ?",
        (org, username),
    )


class AuthError(Exception):
    """An authentication/authorization refusal safe to surface to the client."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class AuthService:
    def __init__(
        self,
        config: ControlPlaneConfig,
        lifecycle: ProfileLifecycle | None = None,
        license_service: LicenseService | None = None,
    ) -> None:
        self._config = config
        self._lifecycle = lifecycle or ProfileLifecycle()
        self._license = license_service or LicenseService(None)

    # --- Local fallback (R4.3) ----------------------------------------------

    def local_login(
        self,
        conn: sqlite3.Connection,
        *,
        org: str,
        username: str,
        password: str,
        now: datetime | None = None,
    ) -> IssuedSession:
        if not self._config.local_login_enabled:
            raise AuthError(
                "local password login is disabled by the administrator",
                status_code=403,
            )
        moment = now or datetime.now(UTC)
        if self._config.login_lockout_threshold > 0:
            failures = _recent_login_failures(
                conn,
                org=org,
                username=username,
                window_seconds=self._config.login_lockout_window_seconds,
                now=moment,
            )
            if failures >= self._config.login_lockout_threshold:
                raise AuthError(
                    "登录失败次数过多，账号已临时锁定，请稍后再试",
                    status_code=429,
                )
        self._license.enforce_login(conn)
        user = conn.execute(
            """
            SELECT u.id, u.password_hash, u.status, u.org_id
            FROM users u JOIN organizations o ON o.id = u.org_id
            WHERE o.name = ? AND u.username = ?
            """,
            (org, username),
        ).fetchone()
        if user is None or not verify_password(password, user[1]):
            # Commit the failure accounting before the raised AuthError unwinds
            # the caller's transaction: a rollback must not erase the lockout
            # trail (HTTP handlers let the exception escape the with-block).
            with conn:
                _record_login_failure(conn, org=org, username=username, now=moment)
            raise AuthError("invalid organization, username or password", status_code=401)
        if user[2] != "active":
            raise AuthError("user is not active", status_code=403)
        _clear_login_failures(conn, org=org, username=username)
        issued = self._issue(conn, user[0], idp="local")
        record_event(
            conn,
            action="auth.login",
            actor_id=user[0],
            org_id=user[3],
            detail={"idp": "local"},
        )
        return issued

    def change_password(
        self,
        conn: sqlite3.Connection,
        *,
        user_id: str,
        current_password: str,
        new_password: str,
        keep_session_id: str | None = None,
    ) -> None:
        """Rotate a local password: verify the old one, enforce policy, revoke other sessions."""

        row = conn.execute(
            "SELECT password_hash, org_id FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if row is None:
            raise AuthError("user not found", status_code=404)
        stored = row[0]
        if stored is None:
            raise AuthError("SSO 账号请通过企业身份提供方修改密码", status_code=400)
        if not verify_password(current_password, stored):
            raise AuthError("当前密码不正确", status_code=401)
        minimum = self._config.password_min_length
        if len(new_password) < minimum:
            raise AuthError(f"新密码至少需要 {minimum} 个字符", status_code=400)
        if new_password == current_password:
            raise AuthError("新密码不能与当前密码相同", status_code=400)
        conn.execute(
            """
            UPDATE users
            SET password_hash = ?, must_change_password = 0, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (hash_password(new_password), user_id),
        )
        if keep_session_id is not None:
            conn.execute(
                "DELETE FROM sessions WHERE user_id = ? AND id != ?",
                (user_id, keep_session_id),
            )
        else:
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        record_event(
            conn,
            action="auth.password_change",
            actor_id=user_id,
            org_id=row[1],
            detail={"idp": "local"},
        )

    # --- OIDC SSO (R4.1, R4.4) ----------------------------------------------

    def begin_oidc(self, conn: sqlite3.Connection) -> str:
        """Persist a one-time state/nonce pair and return the redirect URL."""

        oidc = self._require_oidc()
        state = secrets.token_urlsafe(16)
        nonce = secrets.token_urlsafe(16)
        expires_at = datetime.now(UTC) + _OIDC_REQUEST_TTL
        conn.execute(
            "INSERT INTO oidc_requests (state, nonce, expires_at) VALUES (?, ?, ?)",
            (state, nonce, expires_at.isoformat()),
        )
        return authorization_url(oidc, state=state, nonce=nonce)

    def complete_oidc(
        self,
        conn: sqlite3.Connection,
        *,
        code: str,
        state: str,
        http_post: HttpPost = urllib_post,
        http_get: HttpGet = urllib_get,
    ) -> IssuedSession:
        oidc = self._require_oidc()
        self._license.enforce_login(conn)
        nonce = self._consume_oidc_request(conn, state)
        try:
            id_token = exchange_code(oidc, code, http_post)
            claims = decode_id_token(oidc, id_token, nonce=nonce, http_get=http_get)
        except (ValueError, jwt.PyJWTError) as exc:
            # Keep token material and verifier internals out of the response.
            raise AuthError("OIDC token validation failed", status_code=401) from exc
        identity = map_claims(oidc, claims)
        user_id = self._upsert_sso_user(conn, identity)
        issued = self._issue(conn, user_id, idp="oidc")
        record_event(
            conn,
            action="auth.login",
            actor_id=user_id,
            org_id=identity.org_id,
            detail={"idp": "oidc"},
        )
        return issued

    def _require_oidc(self) -> OIDCConfig:
        if self._config.oidc is None:
            raise AuthError("OIDC SSO is not configured", status_code=404)
        return self._config.oidc

    def _consume_oidc_request(self, conn: sqlite3.Connection, state: str) -> str:
        row = conn.execute(
            "SELECT nonce, expires_at FROM oidc_requests WHERE state = ?",
            (state,),
        ).fetchone()
        if row is None:
            raise AuthError("unknown or already used OIDC state")
        conn.execute("DELETE FROM oidc_requests WHERE state = ?", (state,))
        expires_at = datetime.fromisoformat(row[1])
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= datetime.now(UTC):
            raise AuthError("OIDC login request has expired")
        return row[0]

    def _upsert_sso_user(self, conn: sqlite3.Connection, identity: MappedIdentity) -> str:
        organization = conn.execute(
            "SELECT status FROM organizations WHERE id = ?",
            (identity.org_id,),
        ).fetchone()
        if organization is None or organization[0] != "active":
            raise AuthError(
                "organization claim does not map to an active organization",
                status_code=403,
            )
        existing = conn.execute(
            "SELECT id, status, profile_id FROM users WHERE org_id = ? AND subject = ?",
            (identity.org_id, identity.subject),
        ).fetchone()
        if existing is not None:
            if existing[1] != "active":
                raise AuthError("user is not active", status_code=403)
            user_id = existing[0]
            conn.execute(
                "UPDATE users SET username = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (identity.username, user_id),
            )
            if existing[2] is None:
                self._lifecycle.ensure_profile(conn, user_id)
        else:
            self._license.enforce_provision(conn)
            user_id = self._lifecycle.provision_user(
                conn,
                identity.org_id,
                identity.username,
                subject=identity.subject,
            )
            record_event(
                conn,
                action="user.provision",
                actor_id=user_id,
                org_id=identity.org_id,
                target=user_id,
                detail={"source": "oidc-jit"},
            )
        for role_name in sorted(identity.roles):
            self._assign_named_role(conn, user_id, identity.org_id, role_name)
        return user_id

    @staticmethod
    def _assign_named_role(
        conn: sqlite3.Connection,
        user_id: str,
        org_id: str,
        role_name: str,
    ) -> None:
        role = conn.execute(
            """
            SELECT id FROM roles
            WHERE name = ? AND (org_id = ? OR (org_id IS NULL AND builtin = 1))
            """,
            (role_name, org_id),
        ).fetchone()
        if role is None:
            raise AuthError(f"role mapping points at an unknown role: {role_name}")
        assign_role(conn, user_id, role[0])

    def _issue(self, conn: sqlite3.Connection, user_id: str, *, idp: str) -> IssuedSession:
        return issue_session(
            conn,
            user_id,
            idp=idp,
            ttl_seconds=self._config.session_ttl_seconds,
        )


__all__ = ["AuthError", "AuthService"]
