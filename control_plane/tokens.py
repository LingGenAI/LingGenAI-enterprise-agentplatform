"""Personal access tokens (PAT): unattended per-user credentials for the gateway (V1.1 B7).

A PAT is shown once at creation; only its SHA-256 digest is stored. The model
gateway accepts either a dashboard session or a PAT as bearer, so a personal
agent can call ``/v1/models`` and ``/v1/chat/completions`` without keeping a
password. PATs are gateway-only: management routes keep requiring an interactive
session, and every PAT is bounded by an explicit expiry and the ``agent.use``
scope. Revoked tokens, expired tokens and disabled owners all fail closed.
"""

from __future__ import annotations

import secrets
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .security import token_digest
from .service_accounts import verify_service_token
from .sessions import verify_session

PAT_PREFIX = "eap_pat_"
PAT_SCOPES = ("agent.use",)
DEFAULT_TTL_DAYS = 90
MAX_TTL_DAYS = 365


def _parse(raw: str) -> datetime:
    moment = datetime.fromisoformat(raw)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class IssuedToken:
    """The only place the plaintext PAT appears: returned to the caller once."""

    token_id: str
    token: str
    name: str
    scopes: tuple[str, ...]
    expires_at: datetime


def create_token(
    conn: sqlite3.Connection,
    *,
    user_id: str,
    org_id: str,
    name: str,
    expires_in_days: int = DEFAULT_TTL_DAYS,
    scopes: tuple[str, ...] = PAT_SCOPES,
    now: datetime | None = None,
) -> IssuedToken:
    clean = name.strip()
    if not clean or len(clean) > 80:
        raise ValueError("token name must be 1-80 characters")
    if not 1 <= expires_in_days <= MAX_TTL_DAYS:
        raise ValueError(f"expires_in_days must be between 1 and {MAX_TTL_DAYS}")
    chosen = tuple(scopes)
    if not chosen or any(scope not in PAT_SCOPES for scope in chosen):
        raise ValueError(f"scopes must be a non-empty subset of: {', '.join(PAT_SCOPES)}")
    moment = now or datetime.now(UTC)
    token = f"{PAT_PREFIX}{secrets.token_urlsafe(32)}"
    token_id = f"pat_{uuid.uuid4().hex}"
    expires_at = moment + timedelta(days=expires_in_days)
    try:
        conn.execute(
            """
            INSERT INTO personal_access_tokens
                (id, user_id, org_id, name, token_hash, scopes, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                token_id,
                user_id,
                org_id,
                clean,
                token_digest(token),
                ",".join(chosen),
                expires_at.isoformat(),
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"a token named {clean!r} already exists") from exc
    return IssuedToken(token_id, token, clean, chosen, expires_at)


def list_tokens(conn: sqlite3.Connection, user_id: str) -> list[tuple]:
    """Inventory rows without digests: id, name, scopes, expires, last used, created, status."""

    return conn.execute(
        """
        SELECT id, name, scopes, expires_at, last_used_at, created_at, status
        FROM personal_access_tokens WHERE user_id = ?
        ORDER BY created_at, id
        """,
        (user_id,),
    ).fetchall()


def revoke_token(conn: sqlite3.Connection, *, user_id: str, token_id: str) -> bool:
    """Revoke one of the caller's own tokens; someone else's id is a miss."""

    cursor = conn.execute(
        """
        UPDATE personal_access_tokens SET status = 'revoked'
        WHERE id = ? AND user_id = ? AND status = 'active'
        """,
        (token_id, user_id),
    )
    return cursor.rowcount > 0


def verify_pat(
    conn: sqlite3.Connection,
    token: str,
    *,
    now: datetime | None = None,
) -> tuple | None:
    """Return the gateway identity row for a live PAT, mirroring ``verify_session``.

    The tuple is (id, user_id, expires_at, idp, status, org_id, username) — the
    same shape a session yields — with ``idp`` = ``"pat"`` and ``id`` = token id.
    A successful check touches ``last_used_at`` so owners can audit usage.
    """

    if not token or not token.startswith(PAT_PREFIX):
        return None
    row = conn.execute(
        """
        SELECT p.id, p.user_id, p.expires_at, 'pat', u.status, p.org_id, u.username, p.scopes
        FROM personal_access_tokens p
        JOIN users u ON u.id = p.user_id
        WHERE p.token_hash = ? AND p.status = 'active'
        """,
        (token_digest(token),),
    ).fetchone()
    if row is None:
        return None
    moment = now or datetime.now(UTC)
    if _parse(row[2]) <= moment:
        return None
    if row[4] != "active":
        return None
    if "agent.use" not in row[7].split(","):
        return None
    conn.execute(
        "UPDATE personal_access_tokens SET last_used_at = ? WHERE id = ?",
        (moment.isoformat(), row[0]),
    )
    return row[:7]


def verify_gateway_token(
    conn: sqlite3.Connection,
    token: str,
    *,
    now: datetime | None = None,
    require_any: tuple[str, ...] | None = None,
) -> tuple | None:
    """Gateway bearer resolution: session, then PAT, then service account token.

    ``require_any`` narrows which service-token scopes pass (PATs and sessions
    always carry the full gateway surface); None keeps the ``agent.use`` check.
    """

    row = verify_session(conn, token, now=now)
    if row is not None:
        return row
    row = verify_pat(conn, token, now=now)
    if row is not None:
        return row
    return verify_service_token(conn, token, now=now, require_any=require_any)


__all__ = [
    "DEFAULT_TTL_DAYS",
    "MAX_TTL_DAYS",
    "PAT_PREFIX",
    "PAT_SCOPES",
    "IssuedToken",
    "create_token",
    "list_tokens",
    "revoke_token",
    "verify_gateway_token",
    "verify_pat",
]
