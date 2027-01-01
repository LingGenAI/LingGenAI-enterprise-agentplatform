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
from .security import hash_password, validate_password_strength, verify_password

#: W30 login lockout: five misses buys a fifteen-minute lock.
LOGIN_FAILURE_THRESHOLD = 5
LOGIN_LOCKOUT_SECONDS = 900


def _parse_ts(raw: str) -> datetime:
    moment = datetime.fromisoformat(raw)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
from .sessions import IssuedSession, issue_session
from .trial import TrialError, enforce_trial_on_login

_OIDC_REQUEST_TTL = timedelta(minutes=10)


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
        self._license = license_service or LicenseService(None)

    # --- Local fallback (R4.3) ----------------------------------------------

    def local_login(
        self,
        conn: sqlite3.Connection,
        *,
        org: str,
        username: str,
        password: str,
    ) -> IssuedSession:
        if not self._config.local_login_enabled:
            raise AuthError(
                "local password login is disabled by the administrator",
                status_code=403,
            )
        self._license.enforce_login(conn)
        user = conn.execute(
            """
            SELECT u.id, u.password_hash, u.status, u.org_id,
                   u.failed_login_count, u.locked_until
            FROM users u JOIN organizations o ON o.id = u.org_id
            WHERE o.name = ? AND u.username = ?
            """,
            (org, username),
        ).fetchone()
        moment = datetime.now(UTC)
        if user is not None and user[5]:
            locked_until = _parse_ts(user[5])
            if locked_until > moment:
                minutes = max(1, int((locked_until - moment).total_seconds() // 60) + 1)
                raise AuthError(
                    f"account is locked; try again in about {minutes} minute(s)",
                    status_code=401,
                )
        if user is None or not verify_password(password, user[1]):
            self._count_login_failure(conn, user, org, username, moment)
            raise AuthError("invalid organization, username or password", status_code=401)
        self._enforce_trial(conn, user[0])
        if user[2] != "active":
            raise AuthError("user is not active", status_code=403)
        # W30: a successful login wipes the failure slate clean.
        conn.execute(
            "UPDATE users SET failed_login_count = 0, locked_until = NULL WHERE id = ?",
            (user[0],),
        )
        issued = self._issue(conn, user[0], idp="local")
        record_event(
            conn,
            action="auth.login",
            actor_id=user[0],
            org_id=user[3],
            detail={"idp": "local"},
        )
        return issued

    def _count_login_failure(
        self,
        conn: sqlite3.Connection,
        user: tuple | None,
        org: str,
        username: str,
        moment: datetime,
    ) -> None:
        """W30: count the miss; the 5th strike locks the account 15 minutes.

        Committed HERE, not by the caller: the caller's ``with conn`` rolls
        back on the AuthError this miss produces, and a failure counter that
        rolls back with the request is no counter at all.
        """

        if user is None:
            # An unknown principal gets no row to count against — but the
            # miss is still auditable.
            record_event(
                conn, action="auth.login_failed", org_id=None,
                detail={"idp": "local", "org": org, "username": username},
            )
            conn.commit()
            return
        count = (user[4] or 0) + 1
        if count >= LOGIN_FAILURE_THRESHOLD:
            locked_until = moment + timedelta(seconds=LOGIN_LOCKOUT_SECONDS)
            conn.execute(
                "UPDATE users SET failed_login_count = ?, locked_until = ? WHERE id = ?",
                (count, locked_until.isoformat(), user[0]),
            )
            record_event(
                conn,
                action="auth.lockout",
                actor_id=user[0],
                org_id=user[3],
                detail={"failures": count, "locked_minutes": LOGIN_LOCKOUT_SECONDS // 60},
            )
        else:
            conn.execute(
                "UPDATE users SET failed_login_count = ? WHERE id = ?",
                (count, user[0]),
            )
        record_event(
            conn,
            action="auth.login_failed",
            actor_id=user[0],
            org_id=user[3],
            detail={"idp": "local", "failures": count},
        )
        conn.commit()

    def change_password(
        self,
        conn: sqlite3.Connection,
        *,
        user_id: str,
        current_password: str,
        new_password: str,
    ) -> None:
        """Self-service password change (W31), on the W30 policy rails.

        A wrong CURRENT password is a credential attempt like any other: it
        feeds the same failure counter and lockout. The caller commits on
        success; the failure path commits itself (W30's rollback lesson).
        """

        row = conn.execute(
            "SELECT password_hash, org_id, failed_login_count, locked_until "
            "FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if row is None or row[0] is None:
            raise AuthError(
                "this account has no local password to change",
                status_code=400,
            )
        if not verify_password(current_password, row[0]):
            user = (user_id, row[0], "active", row[1], row[2], row[3])
            self._count_login_failure(
                conn, user, org="", username=user_id, moment=datetime.now(UTC)
            )
            raise AuthError("current password is incorrect", status_code=401)
        weak = validate_password_strength(new_password)
        if weak is not None:
            raise AuthError(weak, status_code=400)
        conn.execute(
            "UPDATE users SET password_hash = ?, failed_login_count = 0, "
            "locked_until = NULL WHERE id = ?",
            (hash_password(new_password), user_id),
        )
        record_event(
            conn,
            action="auth.password_changed",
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
            user_id = existing[0]
            self._enforce_trial(conn, user_id)
            if existing[1] != "active":
                raise AuthError("user is not active", status_code=403)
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

    def _enforce_trial(self, conn: sqlite3.Connection, user_id: str) -> None:
        """Lazy expiry sweep: an overdue trial can never obtain a new session."""

        try:
            enforce_trial_on_login(conn, user_id, self._lifecycle)
        except TrialError as exc:
            raise AuthError(str(exc), status_code=exc.status_code) from exc

    def _issue(self, conn: sqlite3.Connection, user_id: str, *, idp: str) -> IssuedSession:
        return issue_session(
            conn,
            user_id,
            idp=idp,
            ttl_seconds=self._config.session_ttl_seconds,
        )


__all__ = ["AuthError", "AuthService"]
