"""Trial invite codes: single-use, expiring, org-scoped (R-T1).

An invite is a capability to create exactly ``max_uses`` trial accounts in one
organization. Only the SHA-256 digest of the code is stored; the plaintext is
returned once at creation. Redemption is an atomic conditional UPDATE so two
concurrent registrations cannot spend the same last use.
"""

from __future__ import annotations

import secrets
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .security import token_digest

_DEFAULT_INVITE_TTL = timedelta(days=7)


class InviteError(Exception):
    """An invite refusal that is safe to show to the person registering."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class IssuedInvite:
    """The only place the plaintext invite code appears."""

    invite_id: str
    code: str
    org_id: str
    role: str
    trial_days: int
    expires_at: datetime


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _format(moment: datetime) -> str:
    return moment.isoformat()


def _parse(raw: str) -> datetime:
    moment = datetime.fromisoformat(raw)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _role_id(conn: sqlite3.Connection, org_id: str, role: str) -> str:
    row = conn.execute(
        """
        SELECT id FROM roles
        WHERE name = ? AND (org_id = ? OR (org_id IS NULL AND builtin = 1))
        """,
        (role, org_id),
    ).fetchone()
    if row is None:
        raise InviteError(f"invite role does not exist: {role}")
    return row[0]


def create_invite(
    conn: sqlite3.Connection,
    org_id: str,
    *,
    role: str = "user",
    trial_days: int,
    created_by: str | None = None,
    max_uses: int = 1,
    ttl_seconds: int | None = None,
    now: datetime | None = None,
) -> IssuedInvite:
    """Mint an invite for an active organization; the code is shown only once."""

    if trial_days <= 0:
        raise InviteError("trial_days must be positive")
    if max_uses <= 0:
        raise InviteError("max_uses must be positive")
    organization = conn.execute(
        "SELECT status FROM organizations WHERE id = ?", (org_id,)
    ).fetchone()
    if organization is None or organization[0] != "active":
        raise InviteError("organization must exist and be active")
    _role_id(conn, org_id, role)
    expires_at = (now or _utcnow()) + (
        timedelta(seconds=ttl_seconds) if ttl_seconds is not None else _DEFAULT_INVITE_TTL
    )
    invite_id = f"invite_{uuid.uuid4().hex}"
    code = secrets.token_urlsafe(24)
    conn.execute(
        """
        INSERT INTO trial_invites
            (id, org_id, code_hash, role, trial_days, max_uses, expires_at, created_by)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            invite_id,
            org_id,
            token_digest(code),
            role,
            trial_days,
            max_uses,
            _format(expires_at),
            created_by,
        ),
    )
    return IssuedInvite(invite_id, code, org_id, role, trial_days, expires_at)


def consume_invite(
    conn: sqlite3.Connection,
    code: str,
    *,
    now: datetime | None = None,
) -> tuple[str, str, str, int]:
    """Spend one use of a live invite and return ``(invite_id, org_id, role, trial_days)``.

    The conditional UPDATE is the concurrency guard: whichever registration
    takes the final use wins, the other sees zero rows and is refused.
    """

    row = conn.execute(
        """
        SELECT id, org_id, role, trial_days, max_uses, used_count, expires_at, revoked_at
        FROM trial_invites WHERE code_hash = ?
        """,
        (token_digest(code or ""),),
    ).fetchone()
    if row is None:
        raise InviteError("unknown invite code", status_code=404)
    if row[7] is not None:
        raise InviteError("invite has been revoked", status_code=403)
    if _parse(row[6]) <= (now or _utcnow()):
        raise InviteError("invite has expired", status_code=403)
    cursor = conn.execute(
        """
        UPDATE trial_invites SET used_count = used_count + 1
        WHERE id = ? AND used_count < max_uses AND revoked_at IS NULL
        """,
        (row[0],),
    )
    if cursor.rowcount != 1:
        raise InviteError("invite has already been used", status_code=403)
    return row[0], row[1], row[2], row[3]


def revoke_invite(conn: sqlite3.Connection, invite_id: str) -> None:
    """Stop an invite from being redeemed again; already-created users are untouched."""

    cursor = conn.execute(
        "UPDATE trial_invites SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
        (_format(_utcnow()), invite_id),
    )
    if cursor.rowcount != 1:
        raise InviteError("invite not found or already revoked", status_code=404)


def list_invites(conn: sqlite3.Connection, org_id: str) -> list[dict]:
    """Org-scoped invite inventory; code digests are never returned."""

    rows = conn.execute(
        """
        SELECT id, role, trial_days, max_uses, used_count, expires_at, created_at, revoked_at
        FROM trial_invites WHERE org_id = ? ORDER BY created_at DESC
        """,
        (org_id,),
    ).fetchall()
    return [
        {
            "id": row[0],
            "role": row[1],
            "trial_days": row[2],
            "max_uses": row[3],
            "used_count": row[4],
            "expires_at": row[5],
            "created_at": row[6],
            "revoked_at": row[7],
        }
        for row in rows
    ]


__all__ = [
    "InviteError",
    "IssuedInvite",
    "consume_invite",
    "create_invite",
    "list_invites",
    "revoke_invite",
]
