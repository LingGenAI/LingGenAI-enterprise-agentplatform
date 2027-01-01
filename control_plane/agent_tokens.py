"""Agent token lifecycle (Track A · A1): issue, verify, revoke.

An agent token is the machine credential an enrolled agent presents to the
control plane and, later, the model gateway. Like sessions, only the SHA-256
digest is stored — the plaintext ``agt_…`` value appears exactly once, in the
issue response. Tokens are short-lived (TTL capped at one hour) and every
verification consults the row, so a revoke — or the agent being suspended or
retired — takes effect on the very next check.

Issue requires the agent to be ``active``; write helpers run on the caller's
connection without committing, so callers define the transaction boundary.
"""

from __future__ import annotations

import secrets
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .managed import clamp_ttl, get_managed_settings
from .security import token_digest

#: Short-lived by design (A1-1): one hour is the ceiling, not a default habit.
MAX_TTL_SECONDS = 3600

_TOKEN_PREFIX = "agt_"


class AgentTokenError(Exception):
    """A token refusal safe to surface to the client."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class IssuedAgentToken:
    """The only place the plaintext token appears: returned to the caller once."""

    token_id: str
    token: str
    agent_id: str
    org_id: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class AgentTokenContext:
    """What a verified token tells the caller about its agent."""

    token_id: str
    agent_id: str
    org_id: str
    agent_name: str
    owner_id: str
    lifecycle_state: str


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _format(moment: datetime) -> str:
    return moment.isoformat()


def _parse(raw: str) -> datetime:
    moment = datetime.fromisoformat(raw)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _require_agent_state(
    conn: sqlite3.Connection, agent_id: str, org_id: str, expected: str = "active"
) -> None:
    row = conn.execute(
        "SELECT lifecycle_state FROM agents WHERE id = ? AND org_id = ?",
        (agent_id, org_id),
    ).fetchone()
    if row is None:
        raise AgentTokenError("agent not found", status_code=404)
    if row[0] != expected:
        raise AgentTokenError(
            f"agent is {row[0]}; only {expected} agents can be issued tokens",
            status_code=409,
        )


def issue_agent_token(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    agent_id: str,
    issued_by: str,
    ttl_seconds: int = MAX_TTL_SECONDS,
    device_id: str = "",
    now: datetime | None = None,
) -> IssuedAgentToken:
    """Issue a short-lived machine credential for one active agent."""

    if ttl_seconds <= 0 or ttl_seconds > MAX_TTL_SECONDS:
        raise AgentTokenError(
            f"ttl_seconds must be within (0, {MAX_TTL_SECONDS}]"
        )
    # Org-level managed limits (A3-2): tighten, never widen.
    ttl_seconds = clamp_ttl(
        ttl_seconds, get_managed_settings(conn, org_id)["agent_token_max_ttl"]
    )
    _require_agent_state(conn, agent_id, org_id)
    moment = now or _utcnow()
    token = _TOKEN_PREFIX + secrets.token_urlsafe(32)
    token_id = f"agt_{uuid.uuid4().hex}"
    expires_at = moment + timedelta(seconds=ttl_seconds)
    conn.execute(
        """
        INSERT INTO agent_tokens
            (id, org_id, agent_id, token_hash, key_hint, issued_by, device_id,
             issued_at, expires_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            token_id,
            org_id,
            agent_id,
            token_digest(token),
            token[-4:],
            issued_by,
            device_id,
            _format(moment),
            _format(expires_at),
        ),
    )
    return IssuedAgentToken(
        token_id=token_id,
        token=token,
        agent_id=agent_id,
        org_id=org_id,
        expires_at=expires_at,
    )


def verify_agent_token(
    conn: sqlite3.Connection,
    token: str,
    *,
    now: datetime | None = None,
) -> AgentTokenContext | None:
    """Resolve a bearer token to its agent, or None for anything stale.

    Checks hash hit, no revoke, unexpired and the agent still ``active``;
    a hit also bumps the usage counters (the caller commits).
    """

    if not token:
        return None
    row = conn.execute(
        """
        SELECT t.id, t.agent_id, t.org_id, t.expires_at, t.revoked_at,
               a.name, a.owner_id, a.lifecycle_state
        FROM agent_tokens t
        JOIN agents a ON a.id = t.agent_id
        WHERE t.token_hash = ?
        """,
        (token_digest(token),),
    ).fetchone()
    if row is None:
        return None
    if row[4] is not None:
        return None
    if _parse(row[3]) <= (now or _utcnow()):
        return None
    if row[7] != "active":
        return None
    conn.execute(
        """
        UPDATE agent_tokens
        SET last_used_at = ?, use_count = use_count + 1
        WHERE id = ?
        """,
        (_format(now or _utcnow()), row[0]),
    )
    return AgentTokenContext(
        token_id=row[0],
        agent_id=row[1],
        org_id=row[2],
        agent_name=row[5],
        owner_id=row[6],
        lifecycle_state=row[7],
    )


_TOKEN_COLUMNS = (
    "id, agent_id, org_id, key_hint, device_id, issued_by, issued_at, "
    "expires_at, revoked_at, last_used_at, use_count"
)


def _row_to_token(row: tuple) -> dict:
    keys = (
        "id",
        "agent_id",
        "org_id",
        "key_hint",
        "device_id",
        "issued_by",
        "issued_at",
        "expires_at",
        "revoked_at",
        "last_used_at",
        "use_count",
    )
    return dict(zip(keys, row, strict=True))


def list_agent_tokens(
    conn: sqlite3.Connection, *, org_id: str, agent_id: str
) -> list[dict]:
    """Active-and-revoked token metadata for one org-visible agent (no plaintext)."""

    row = conn.execute(
        "SELECT 1 FROM agents WHERE id = ? AND org_id = ?", (agent_id, org_id)
    ).fetchone()
    if row is None:
        raise AgentTokenError("agent not found", status_code=404)
    rows = conn.execute(
        f"SELECT {_TOKEN_COLUMNS} FROM agent_tokens "
        "WHERE agent_id = ? AND org_id = ? ORDER BY issued_at DESC, rowid DESC",
        (agent_id, org_id),
    ).fetchall()
    return [_row_to_token(row) for row in rows]


def revoke_agent_token(
    conn: sqlite3.Connection, *, org_id: str, token_id: str
) -> bool:
    """Revoke one token inside the org. Returns False when it does not exist."""

    cursor = conn.execute(
        """
        UPDATE agent_tokens SET revoked_at = CURRENT_TIMESTAMP
        WHERE id = ? AND org_id = ? AND revoked_at IS NULL
        """,
        (token_id, org_id),
    )
    return cursor.rowcount > 0


def revoke_agent_tokens_for_agent(
    conn: sqlite3.Connection, *, org_id: str, agent_id: str, reason: str = ""
) -> int:
    """Revoke every live token of one agent (lifecycle transitions use this)."""

    del reason  # the caller records the transition reason in its own event log
    cursor = conn.execute(
        """
        UPDATE agent_tokens SET revoked_at = CURRENT_TIMESTAMP
        WHERE agent_id = ? AND org_id = ? AND revoked_at IS NULL
        """,
        (agent_id, org_id),
    )
    return cursor.rowcount


__all__ = [
    "MAX_TTL_SECONDS",
    "AgentTokenContext",
    "AgentTokenError",
    "IssuedAgentToken",
    "issue_agent_token",
    "list_agent_tokens",
    "revoke_agent_token",
    "revoke_agent_tokens_for_agent",
    "verify_agent_token",
]
