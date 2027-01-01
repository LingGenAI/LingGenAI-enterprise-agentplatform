"""Agent-to-agent delegation (OBO) lifecycle (Track A · A1-2).

A delegation is the machine credential that lets one agent — the trustee —
act **on behalf of** another — the delegator. Like agent tokens, the plaintext
``dlgt_…`` value appears exactly once, in the grant response; the ledger keeps
only its SHA-256 digest. Grants require both sides to be ``active`` and are
short-lived (TTL capped at one hour); verification consults the row on every
check, so a revoke — or either agent being suspended or retired — takes effect
on the very next request.

The grant's ``scope`` is an action pattern (exact or trailing-``*`` prefix,
same grammar as policy rules). Enforcement intersects it with BOTH agents'
policy decisions, so a delegation can never widen what either side could do
alone (D12: 交集、不放大).

Chains (W21): a trustee may re-delegate what it received, up to depth
``MAX_DEPTH``. The chain lives on ``parent_delegation_id`` — a re-grant must
name its parent (same org, still valid), be issued by the parent's trustee,
NARROW the scope, and expire no later than the parent. Verification walks the
whole chain and fails closed if ANY hop was revoked, expired, or had an agent
suspended: the child dies with its parent, lazily, without cascade writes.

Write helpers run on the caller's connection without committing.
"""

from __future__ import annotations

import secrets
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .managed import clamp_ttl, get_managed_settings
from .policy import PolicyError, validate_pattern
from .security import token_digest

#: Same short-lived ceiling as agent tokens: one hour, not a standing grant.
MAX_TTL_SECONDS = 3600

#: Chain ceiling (W21): delegator → trustee → sub-trustee (three hops).
MAX_DEPTH = 3

_TOKEN_PREFIX = "dlgt_"


class DelegationError(Exception):
    """A delegation refusal safe to surface to the client."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class IssuedDelegation:
    """The only place the plaintext delegation token appears: once, at grant."""

    delegation_id: str
    token: str
    from_agent_id: str
    to_agent_id: str
    org_id: str
    scope: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class DelegationContext:
    """What a verified delegation credential tells the caller.

    ``agent_chain`` lists the delegators from the ROOT down to this grant's
    own ``from_agent_id`` (a single-hop grant yields one element); ``scopes``
    parallels it with each hop's pattern. Enforcement needs both: the action
    must fall under every scope, and the strictest policy across every agent
    in the chain decides.
    """

    delegation_id: str
    from_agent_id: str
    to_agent_id: str
    org_id: str
    scope: str
    agent_chain: tuple[str, ...] = ()
    scopes: tuple[str, ...] = ()


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _format(moment: datetime) -> str:
    return moment.isoformat()


def _parse(raw: str) -> datetime:
    moment = datetime.fromisoformat(raw)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _require_active(
    conn: sqlite3.Connection, agent_id: str, org_id: str, role: str
) -> None:
    row = conn.execute(
        "SELECT lifecycle_state FROM agents WHERE id = ? AND org_id = ?",
        (agent_id, org_id),
    ).fetchone()
    if row is None:
        raise DelegationError(f"{role} agent not found", status_code=404)
    if row[0] != "active":
        raise DelegationError(
            f"{role} agent is {row[0]}; both sides must be active to delegate",
            status_code=409,
        )


def _scope_narrows(parent: str, child: str) -> bool:
    """Whether the child pattern covers a subset of what the parent covers.

    Same grammar as policy rules (exact or trailing-``*``): a wildcard parent
    accepts anything sharing its prefix (a narrower wildcard included); an
    exact parent accepts only the identical pattern.
    """

    if parent.endswith("*"):
        return child.startswith(parent[:-1])
    return child == parent


def _load_delegation_row(conn: sqlite3.Connection, delegation_id: str, org_id: str):
    """One delegation row (with both agents' lifecycle states) or None."""

    return conn.execute(
        """
        SELECT d.id, d.from_agent_id, d.to_agent_id, d.org_id, d.scope,
               d.expires_at, d.revoked_at, d.parent_delegation_id,
               fa.lifecycle_state, ta.lifecycle_state
        FROM agent_delegations d
        JOIN agents fa ON fa.id = d.from_agent_id
        JOIN agents ta ON ta.id = d.to_agent_id
        WHERE d.id = ? AND d.org_id = ?
        """,
        (delegation_id, org_id),
    ).fetchone()


def grant_delegation(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    from_agent_id: str,
    to_agent_id: str,
    scope: str,
    issued_by: str,
    ttl_seconds: int = MAX_TTL_SECONDS,
    parent_delegation_id: str | None = None,
    now: datetime | None = None,
) -> IssuedDelegation:
    """Grant an on-behalf-of credential — a root hop, or a chained re-grant.

    A re-grant (``parent_delegation_id`` set) must chain off a live parent in
    the same org, be issued by the parent's trustee, narrow the scope, and
    expire no later than the parent. The chain ceiling is ``MAX_DEPTH``.
    """

    if from_agent_id == to_agent_id:
        raise DelegationError("an agent cannot delegate to itself", status_code=400)
    if ttl_seconds <= 0 or ttl_seconds > MAX_TTL_SECONDS:
        raise DelegationError(f"ttl_seconds must be within (0, {MAX_TTL_SECONDS}]")
    # Org-level managed limits (A3-2): tighten, never widen.
    ttl_seconds = clamp_ttl(
        ttl_seconds, get_managed_settings(conn, org_id)["delegation_max_ttl"]
    )
    try:
        scope_pattern = validate_pattern(scope, "scope", allow_star=False)
    except PolicyError as exc:
        raise DelegationError(str(exc)) from exc
    _require_active(conn, from_agent_id, org_id, "delegating")
    _require_active(conn, to_agent_id, org_id, "receiving")

    parent_expires: datetime | None = None
    depth = 1
    if parent_delegation_id is not None:
        parent = _load_delegation_row(conn, parent_delegation_id, org_id)
        if parent is None:
            raise DelegationError("parent delegation not found", status_code=404)
        if parent[6] is not None:
            raise DelegationError("parent delegation was revoked", status_code=409)
        parent_expires = _parse(parent[5])
        if parent_expires <= (now or _utcnow()):
            raise DelegationError("parent delegation has expired", status_code=409)
        if parent[8] != "active" or parent[9] != "active":
            raise DelegationError(
                "parent delegation agents are no longer active", status_code=409
            )
        if parent[2] != from_agent_id:
            raise DelegationError(
                "only the parent's trustee may re-delegate", status_code=403
            )
        if not _scope_narrows(parent[4], scope_pattern):
            raise DelegationError(
                "re-delegation scope must narrow the parent scope", status_code=400
            )
        # Walk up to measure depth (a live parent chain by construction).
        hop = parent
        while hop is not None:
            depth += 1
            hop = (
                _load_delegation_row(conn, hop[7], org_id) if hop[7] else None
            )
        if depth > MAX_DEPTH:
            raise DelegationError(
                f"delegation chain exceeds depth {MAX_DEPTH}", status_code=400
            )

    moment = now or _utcnow()
    token = _TOKEN_PREFIX + secrets.token_urlsafe(32)
    delegation_id = f"dlgt_{uuid.uuid4().hex}"
    expires_at = moment + timedelta(seconds=ttl_seconds)
    if parent_expires is not None and expires_at > parent_expires:
        expires_at = parent_expires  # a child never outlives its parent
    conn.execute(
        """
        INSERT INTO agent_delegations
            (id, org_id, from_agent_id, to_agent_id, token_hash, key_hint, scope,
             issued_by, issued_at, expires_at, parent_delegation_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            delegation_id,
            org_id,
            from_agent_id,
            to_agent_id,
            token_digest(token),
            token[-4:],
            scope_pattern,
            issued_by,
            _format(moment),
            _format(expires_at),
            parent_delegation_id,
        ),
    )
    return IssuedDelegation(
        delegation_id=delegation_id,
        token=token,
        from_agent_id=from_agent_id,
        to_agent_id=to_agent_id,
        org_id=org_id,
        scope=scope_pattern,
        expires_at=expires_at,
    )


def verify_delegation(
    conn: sqlite3.Connection,
    token: str,
    *,
    now: datetime | None = None,
) -> DelegationContext | None:
    """Resolve a delegation credential, or None for anything stale.

    Checks hash hit, no revoke, unexpired, and BOTH agents still ``active``;
    a hit bumps the usage counters (the caller commits). Chained grants walk
    the whole parent chain first — any dead hop kills the child (fail-closed).
    """

    if not token:
        return None
    row = conn.execute(
        """
        SELECT d.id, d.from_agent_id, d.to_agent_id, d.org_id, d.scope,
               d.expires_at, d.revoked_at, d.parent_delegation_id,
               fa.lifecycle_state, ta.lifecycle_state
        FROM agent_delegations d
        JOIN agents fa ON fa.id = d.from_agent_id
        JOIN agents ta ON ta.id = d.to_agent_id
        WHERE d.token_hash = ?
        """,
        (token_digest(token),),
    ).fetchone()
    if row is None:
        return None
    moment = now or _utcnow()
    agent_chain: list[str] = []
    scopes: list[str] = []
    hop = row
    while hop is not None:
        if hop[6] is not None:
            return None
        if _parse(hop[5]) <= moment:
            return None
        if hop[8] != "active" or hop[9] != "active":
            return None
        agent_chain.insert(0, hop[1])
        scopes.insert(0, hop[4])
        hop = (
            conn.execute(
                """
                SELECT d.id, d.from_agent_id, d.to_agent_id, d.org_id, d.scope,
                       d.expires_at, d.revoked_at, d.parent_delegation_id,
                       fa.lifecycle_state, ta.lifecycle_state
                FROM agent_delegations d
                JOIN agents fa ON fa.id = d.from_agent_id
                JOIN agents ta ON ta.id = d.to_agent_id
                WHERE d.id = ? AND d.org_id = ?
                """,
                (hop[7], hop[3]),
            ).fetchone()
            if hop[7]
            else None
        )
    conn.execute(
        """
        UPDATE agent_delegations
        SET last_used_at = ?, use_count = use_count + 1
        WHERE id = ?
        """,
        (_format(moment), row[0]),
    )
    return DelegationContext(
        delegation_id=row[0],
        from_agent_id=row[1],
        to_agent_id=row[2],
        org_id=row[3],
        scope=row[4],
        agent_chain=tuple(agent_chain),
        scopes=tuple(scopes),
    )


_DELEGATION_COLUMNS = (
    "id, org_id, from_agent_id, to_agent_id, scope, key_hint, issued_by, "
    "issued_at, expires_at, revoked_at, last_used_at, use_count, "
    "parent_delegation_id"
)


def _row_to_delegation(row: tuple) -> dict:
    keys = (
        "id",
        "org_id",
        "from_agent_id",
        "to_agent_id",
        "scope",
        "key_hint",
        "issued_by",
        "issued_at",
        "expires_at",
        "revoked_at",
        "last_used_at",
        "use_count",
        "parent_delegation_id",
    )
    return dict(zip(keys, row, strict=True))


def _depth_of(conn: sqlite3.Connection, org_id: str, parent_id: str | None) -> int:
    """Hop count from the root to this grant (parent links, live or not)."""

    depth = 1
    hop_id = parent_id
    seen: set[str] = set()
    while hop_id and hop_id not in seen:
        seen.add(hop_id)
        depth += 1
        row = conn.execute(
            "SELECT parent_delegation_id FROM agent_delegations "
            "WHERE id = ? AND org_id = ?",
            (hop_id, org_id),
        ).fetchone()
        hop_id = row[0] if row else None
    return depth


def list_delegations(
    conn: sqlite3.Connection, *, org_id: str, agent_id: str
) -> list[dict]:
    """Delegations granted BY and TO one org-visible agent (no plaintext)."""

    row = conn.execute(
        "SELECT 1 FROM agents WHERE id = ? AND org_id = ?", (agent_id, org_id)
    ).fetchone()
    if row is None:
        raise DelegationError("agent not found", status_code=404)
    rows = conn.execute(
        f"SELECT {_DELEGATION_COLUMNS} FROM agent_delegations "
        "WHERE org_id = ? AND (from_agent_id = ? OR to_agent_id = ?) "
        "ORDER BY issued_at DESC, rowid DESC",
        (org_id, agent_id, agent_id),
    ).fetchall()
    result = []
    for item in rows:
        record = _row_to_delegation(item)
        record["depth"] = _depth_of(conn, org_id, record["parent_delegation_id"])
        result.append(record)
    return result


def revoke_delegation(
    conn: sqlite3.Connection, *, org_id: str, delegation_id: str
) -> bool:
    """Revoke one delegation inside the org. False when it does not exist."""

    cursor = conn.execute(
        """
        UPDATE agent_delegations SET revoked_at = CURRENT_TIMESTAMP
        WHERE id = ? AND org_id = ? AND revoked_at IS NULL
        """,
        (delegation_id, org_id),
    )
    return cursor.rowcount > 0


def revoke_delegations_for_agent(
    conn: sqlite3.Connection, *, org_id: str, agent_id: str
) -> int:
    """Revoke every live delegation touching one agent (either side).

    Lifecycle transitions use this: a suspended or retired agent neither
    delegates nor accepts delegation.
    """

    cursor = conn.execute(
        """
        UPDATE agent_delegations SET revoked_at = CURRENT_TIMESTAMP
        WHERE org_id = ? AND (from_agent_id = ? OR to_agent_id = ?)
          AND revoked_at IS NULL
        """,
        (org_id, agent_id, agent_id),
    )
    return cursor.rowcount


__all__ = [
    "MAX_DEPTH",
    "MAX_TTL_SECONDS",
    "DelegationContext",
    "DelegationError",
    "IssuedDelegation",
    "grant_delegation",
    "list_delegations",
    "revoke_delegation",
    "revoke_delegations_for_agent",
    "verify_delegation",
]
