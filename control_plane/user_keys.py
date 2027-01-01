"""Self-service user API keys (W25): programmatic access credentials.

Sessions are short-lived browser state and ``agt_`` tokens belong to agents —
a user with scripts, CI jobs, or dashboards had no credential of their own.
A user key fills that slot: ``usr_…`` plaintext appears exactly once, in the
issue response; the ledger keeps only its SHA-256 digest and a 4-char hint.
TTL defaults to 30 days with a 90-day hard ceiling — unlike the one-hour
machine credentials, these are long-lived by design and rotated by revocation.

Verification mirrors ``verify_session``'s row shape exactly, so
``authenticated_user`` resolves a key to "this user, this org, these roles"
with zero per-endpoint changes. A disabled user, a revoked or expired key
answers None on the very next request.
"""

from __future__ import annotations

import secrets
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .audit import record_event
from .security import token_digest

#: Long-lived by design; rotated by revocation, not by brevity.
MAX_TTL_SECONDS = 90 * 86400
DEFAULT_TTL_SECONDS = 30 * 86400

_TOKEN_PREFIX = "usr_"


class UserKeyError(Exception):
    """A user-key refusal safe to surface to the client."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class IssuedUserKey:
    """The only place the plaintext key appears: once, at issue."""

    key_id: str
    token: str
    name: str
    expires_at: datetime


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _format(moment: datetime) -> str:
    return moment.isoformat()


def _parse(raw: str) -> datetime:
    moment = datetime.fromisoformat(raw)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def issue_user_key(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    user_id: str,
    name: str,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    now: datetime | None = None,
) -> IssuedUserKey:
    """Issue one key for one user. Caller commits; audit lands with it."""

    clean_name = name.strip() if isinstance(name, str) else ""
    if not clean_name:
        raise UserKeyError("name must not be empty")
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int):
        raise UserKeyError("ttl_seconds must be an integer")
    if ttl_seconds <= 0 or ttl_seconds > MAX_TTL_SECONDS:
        raise UserKeyError(
            f"ttl_seconds must be within (0, {MAX_TTL_SECONDS}] — 90 days is the ceiling"
        )
    owner = conn.execute(
        "SELECT 1 FROM users WHERE id = ? AND org_id = ? AND status = 'active'",
        (user_id, org_id),
    ).fetchone()
    if owner is None:
        raise UserKeyError("user not found or not active", status_code=404)

    token = _TOKEN_PREFIX + secrets.token_urlsafe(32)
    key_id = f"usrk_{uuid.uuid4().hex}"
    moment = now or _utcnow()
    expires_at = moment + timedelta(seconds=ttl_seconds)
    conn.execute(
        """
        INSERT INTO user_api_keys
            (id, org_id, user_id, name, token_hash, key_hint, expires_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (key_id, org_id, user_id, clean_name, token_digest(token), token[-4:],
         _format(expires_at)),
    )
    record_event(
        conn,
        action="user_key.issued",
        actor_id=user_id,
        org_id=org_id,
        target=key_id,
        detail={"name": clean_name, "ttl_seconds": ttl_seconds},
        initiator_type="user",
        initiator_id=user_id,
    )
    return IssuedUserKey(
        key_id=key_id, token=token, name=clean_name, expires_at=expires_at
    )


def verify_user_key(
    conn: sqlite3.Connection,
    token: str,
    *,
    now: datetime | None = None,
) -> tuple | None:
    """Resolve a key to its user's session-shaped row, or None.

    The row mirrors ``verify_session``: (id, user_id, expires_at, idp,
    u.status, org_id, username) with ``idp='api_key'`` — callers cannot tell
    the two credential kinds apart beyond that marker. A hit bumps the usage
    counters (the caller commits).
    """

    if not token.startswith(_TOKEN_PREFIX):
        return None
    row = conn.execute(
        """
        SELECT k.id, k.user_id, k.expires_at, k.revoked_at, u.status,
               u.org_id, u.username
        FROM user_api_keys k
        JOIN users u ON u.id = k.user_id
        WHERE k.token_hash = ?
        """,
        (token_digest(token),),
    ).fetchone()
    if row is None:
        return None
    if row[3] is not None:
        return None
    if _parse(row[2]) <= (now or _utcnow()):
        return None
    if row[4] != "active":
        return None
    conn.execute(
        "UPDATE user_api_keys SET last_used_at = ?, use_count = use_count + 1 "
        "WHERE id = ?",
        (_format(now or _utcnow()), row[0]),
    )
    return (row[0], row[1], row[2], "api_key", row[4], row[5], row[6])


def list_user_keys(
    conn: sqlite3.Connection, *, org_id: str, user_id: str
) -> list[dict]:
    """One user's own keys (no plaintext, most recent first)."""

    rows = conn.execute(
        """
        SELECT id, name, key_hint, created_at, expires_at, revoked_at,
               last_used_at, use_count
        FROM user_api_keys
        WHERE org_id = ? AND user_id = ?
        ORDER BY created_at DESC, rowid DESC
        """,
        (org_id, user_id),
    ).fetchall()
    keys = (
        "id", "name", "key_hint", "created_at", "expires_at",
        "revoked_at", "last_used_at", "use_count",
    )
    return [dict(zip(keys, row, strict=True)) for row in rows]


def revoke_user_key(
    conn: sqlite3.Connection, *, org_id: str, user_id: str, key_id: str,
) -> bool:
    """Revoke one of the user's own keys. False when it does not exist."""

    cursor = conn.execute(
        "UPDATE user_api_keys SET revoked_at = CURRENT_TIMESTAMP "
        "WHERE id = ? AND org_id = ? AND user_id = ? AND revoked_at IS NULL",
        (key_id, org_id, user_id),
    )
    if cursor.rowcount == 0:
        return False
    record_event(
        conn,
        action="user_key.revoked",
        actor_id=user_id,
        org_id=org_id,
        target=key_id,
        initiator_type="user",
        initiator_id=user_id,
    )
    return True


def list_org_user_keys(conn: sqlite3.Connection, *, org_id: str) -> list[dict]:
    """Every key in one org, with its owner's username (W26 admin view).

    Governance needs the org-wide picture the self-service list cannot give:
    which humans hold live programmatic credentials, and how stale they are.
    No plaintext, most recent first.
    """

    rows = conn.execute(
        """
        SELECT k.id, k.user_id, u.username, k.name, k.key_hint, k.created_at,
               k.expires_at, k.revoked_at, k.last_used_at, k.use_count
        FROM user_api_keys k
        JOIN users u ON u.id = k.user_id
        WHERE k.org_id = ?
        ORDER BY k.created_at DESC, k.rowid DESC
        """,
        (org_id,),
    ).fetchall()
    keys = (
        "id", "user_id", "username", "name", "key_hint", "created_at",
        "expires_at", "revoked_at", "last_used_at", "use_count",
    )
    return [dict(zip(keys, row, strict=True)) for row in rows]


def revoke_org_user_key(
    conn: sqlite3.Connection, *, org_id: str, key_id: str, actor_id: str,
) -> str | None:
    """Revoke ANY key in the org on an administrator's behalf (W26).

    Returns the key's owner when revoked (the caller can notify them), or
    None when the key does not exist in this org. The audit actor is the
    ADMIN, which is exactly the distinction a compliance review needs
    between "the user rotated their own key" and "security killed it".
    """

    row = conn.execute(
        "SELECT user_id FROM user_api_keys WHERE id = ? AND org_id = ?",
        (key_id, org_id),
    ).fetchone()
    if row is None:
        return None
    conn.execute(
        "UPDATE user_api_keys SET revoked_at = CURRENT_TIMESTAMP "
        "WHERE id = ? AND org_id = ? AND revoked_at IS NULL",
        (key_id, org_id),
    )
    record_event(
        conn,
        action="user_key.revoked",
        actor_id=actor_id,
        org_id=org_id,
        target=key_id,
        detail={"owner_id": row[0], "via": "admin"},
        initiator_type="user",
        initiator_id=actor_id,
    )
    return row[0]


__all__ = [
    "DEFAULT_TTL_SECONDS",
    "MAX_TTL_SECONDS",
    "IssuedUserKey",
    "UserKeyError",
    "issue_user_key",
    "list_org_user_keys",
    "list_user_keys",
    "revoke_org_user_key",
    "revoke_user_key",
    "verify_user_key",
]
