"""Dashboard session lifecycle: issue, verify, refresh, revoke (R4.2).

A session row stores only the token digest. Verification checks expiry and the
owning user's status, so disabling a user closes every existing session even
before the freeze path deletes its rows. Refresh rotates the token: the old
session is deleted in the same transaction as the new one is issued.
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .security import new_session_token, token_digest


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _format(moment: datetime) -> str:
    return moment.isoformat()


def _parse(raw: str) -> datetime:
    moment = datetime.fromisoformat(raw)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class IssuedSession:
    """The only place the plaintext token appears: returned to the caller once."""

    session_id: str
    token: str
    user_id: str
    expires_at: datetime


def issue_session(
    conn: sqlite3.Connection,
    user_id: str,
    *,
    idp: str,
    ttl_seconds: int,
    now: datetime | None = None,
) -> IssuedSession:
    moment = now or _utcnow()
    token = new_session_token()
    session_id = f"session_{uuid.uuid4().hex}"
    expires_at = moment + timedelta(seconds=ttl_seconds)
    conn.execute(
        """
        INSERT INTO sessions (id, user_id, token_hash, expires_at, idp)
        VALUES (?, ?, ?, ?, ?)
        """,
        (session_id, user_id, token_digest(token), _format(expires_at), idp),
    )
    return IssuedSession(session_id, token, user_id, expires_at)


def verify_session(
    conn: sqlite3.Connection,
    token: str,
    *,
    now: datetime | None = None,
) -> sqlite3.Row | tuple | None:
    """Return the owning user's row when the bearer token is live."""

    if not token:
        return None
    row = conn.execute(
        """
        SELECT s.id, s.user_id, s.expires_at, s.idp, u.status, u.org_id, u.username
        FROM sessions s
        JOIN users u ON u.id = s.user_id
        WHERE s.token_hash = ?
        """,
        (token_digest(token),),
    ).fetchone()
    if row is None:
        return None
    if _parse(row[2]) <= (now or _utcnow()):
        return None
    if row[4] != "active":
        return None
    return row


def refresh_session(
    conn: sqlite3.Connection,
    token: str,
    *,
    ttl_seconds: int,
    now: datetime | None = None,
) -> IssuedSession | None:
    """Rotate a live session; the presented token stops working immediately."""

    row = verify_session(conn, token, now=now)
    if row is None:
        return None
    conn.execute("DELETE FROM sessions WHERE id = ?", (row[0],))
    return issue_session(conn, row[1], idp=row[3], ttl_seconds=ttl_seconds, now=now)


def revoke_session(conn: sqlite3.Connection, token: str) -> bool:
    """Delete one session by presented token. Returns whether it existed."""

    cursor = conn.execute(
        "DELETE FROM sessions WHERE token_hash = ?",
        (token_digest(token),),
    )
    return cursor.rowcount > 0


def list_user_sessions(conn: sqlite3.Connection, user_id: str) -> list[dict]:
    """A user's own live sessions (W33) — ids and times, never tokens.

    The token never leaves the ledger; what a device-management panel
    needs is "which sessions exist, since when, until when".
    """

    rows = conn.execute(
        "SELECT id, idp, created_at, expires_at FROM sessions "
        "WHERE user_id = ? ORDER BY created_at DESC, rowid DESC",
        (user_id,),
    ).fetchall()
    keys = ("id", "idp", "created_at", "expires_at")
    return [dict(zip(keys, row, strict=True)) for row in rows]


def revoke_session_by_id(
    conn: sqlite3.Connection, session_id: str, user_id: str
) -> bool:
    """Delete ONE OF THE USER'S OWN sessions by id (W33).

    A session id that belongs to somebody else answers False — the caller
    surfaces it as a 404, the same not-found semantics as every other
    recipient-scoped resource.
    """

    cursor = conn.execute(
        "DELETE FROM sessions WHERE id = ? AND user_id = ?",
        (session_id, user_id),
    )
    return cursor.rowcount > 0


def revoke_user_sessions(conn: sqlite3.Connection, user_id: str) -> int:
    """Force a user offline across every device and IdP."""

    cursor = conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    return cursor.rowcount


def purge_expired_sessions(conn: sqlite3.Connection, *, now: datetime | None = None) -> int:
    cursor = conn.execute(
        "DELETE FROM sessions WHERE expires_at <= ?",
        (_format(now or _utcnow()),),
    )
    return cursor.rowcount


__all__ = [
    "IssuedSession",
    "issue_session",
    "list_user_sessions",
    "purge_expired_sessions",
    "refresh_session",
    "revoke_session",
    "revoke_session_by_id",
    "revoke_user_sessions",
    "verify_session",
]
