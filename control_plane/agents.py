"""Agent registry domain (Track A · A0): roster, metadata, lifecycle.

An agent is a non-human member of an organization's roster: owner, optional
sponsor and team, risk tier, version and a blueprint (model route / connectors
/ tools as JSON). Every read and write is scoped to the caller's organization —
a foreign agent is indistinguishable from a missing one (404).

Lifecycle (state machine):

    draft -> registered -> approved -> active -> suspended -> retired
    (any non-retired state may go straight to retired)

``approved`` requires an actor other than the agent's owner (separation of
duties). Transitions append to ``agent_lifecycle_events``; HTTP callers also
record an audit event. All write helpers run on the caller's connection without
committing; wrap calls in a transaction to define the commit boundary.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass

from .agent_tokens import revoke_agent_tokens_for_agent
from .delegations import revoke_delegations_for_agent

STATES: tuple[str, ...] = (
    "draft",
    "registered",
    "approved",
    "active",
    "suspended",
    "retired",
)
RISK_TIERS: tuple[str, ...] = ("low", "medium", "high")
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("registered", "retired"),
    "registered": ("approved", "retired"),
    "approved": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}

_AGENT_COLUMNS = (
    "id, org_id, name, description, owner_id, sponsor_id, team_id, "
    "cost_center, risk_tier, version, lifecycle_state, blueprint, "
    "created_at, updated_at, last_seen_at, runtime_capabilities"
)
_UPDATABLE_FIELDS = frozenset(
    {
        "name",
        "description",
        "owner_id",
        "sponsor_id",
        "team_id",
        "cost_center",
        "risk_tier",
        "version",
        "blueprint",
    }
)


class AgentError(Exception):
    """A registry refusal safe to surface to the client."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class Agent:
    id: str
    org_id: str
    name: str
    description: str
    owner_id: str
    sponsor_id: str | None
    team_id: str | None
    cost_center: str
    risk_tier: str
    version: str
    lifecycle_state: str
    blueprint: dict
    created_at: str
    updated_at: str
    last_seen_at: str | None = None
    runtime_capabilities: dict | None = None


def _new_id() -> str:
    return f"agent_{uuid.uuid4().hex}"


def _row_to_agent(row: tuple) -> Agent:
    blueprint = json.loads(row[11]) if row[11] else {}
    capabilities = json.loads(row[15]) if row[15] else {}
    return Agent(
        id=row[0],
        org_id=row[1],
        name=row[2],
        description=row[3],
        owner_id=row[4],
        sponsor_id=row[5],
        team_id=row[6],
        cost_center=row[7],
        risk_tier=row[8],
        version=row[9],
        lifecycle_state=row[10],
        blueprint=blueprint,
        created_at=row[12],
        updated_at=row[13],
        last_seen_at=row[14],
        runtime_capabilities=capabilities or None,
    )


def _require_org_user(
    conn: sqlite3.Connection, org_id: str, user_id: str, field: str
) -> None:
    row = conn.execute("SELECT org_id FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None or row[0] != org_id:
        raise AgentError(f"{field} must be a user in the same organization")


def _require_org_team(conn: sqlite3.Connection, org_id: str, team_id: str) -> None:
    row = conn.execute("SELECT org_id FROM teams WHERE id = ?", (team_id,)).fetchone()
    if row is None or row[0] != org_id:
        raise AgentError("team_id must be a team in the same organization")


def _validate_risk_tier(risk_tier: str) -> None:
    if risk_tier not in RISK_TIERS:
        raise AgentError(f"risk_tier must be one of {', '.join(RISK_TIERS)}")


def _validate_blueprint(blueprint: object) -> str:
    if not isinstance(blueprint, dict):
        raise AgentError("blueprint must be a JSON object")
    try:
        return json.dumps(blueprint, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise AgentError("blueprint must be JSON-serializable") from exc


def _record_lifecycle(
    conn: sqlite3.Connection,
    *,
    agent_id: str,
    org_id: str,
    from_state: str | None,
    to_state: str,
    actor_id: str,
    reason: str,
) -> None:
    conn.execute(
        """
        INSERT INTO agent_lifecycle_events
            (agent_id, org_id, from_state, to_state, actor_id, reason)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (agent_id, org_id, from_state, to_state, actor_id, reason),
    )


def get_agent(conn: sqlite3.Connection, agent_id: str, *, org_id: str) -> Agent:
    row = conn.execute(
        f"SELECT {_AGENT_COLUMNS} FROM agents WHERE id = ? AND org_id = ?",
        (agent_id, org_id),
    ).fetchone()
    if row is None:
        raise AgentError("agent not found", status_code=404)
    return _row_to_agent(row)


def register_agent(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    name: str,
    owner_id: str,
    description: str = "",
    sponsor_id: str | None = None,
    team_id: str | None = None,
    cost_center: str = "",
    risk_tier: str = "medium",
    version: str = "0.1.0",
    blueprint: dict | None = None,
) -> Agent:
    """Create a draft agent on the org's roster. Names are unique per org."""

    clean_name = name.strip()
    if not clean_name:
        raise AgentError("name must not be empty")
    _require_org_user(conn, org_id, owner_id, "owner_id")
    if sponsor_id is not None:
        _require_org_user(conn, org_id, sponsor_id, "sponsor_id")
    if team_id is not None:
        _require_org_team(conn, org_id, team_id)
    _validate_risk_tier(risk_tier)
    blueprint_json = _validate_blueprint(blueprint if blueprint is not None else {})
    existing = conn.execute(
        "SELECT 1 FROM agents WHERE org_id = ? AND name = ?",
        (org_id, clean_name),
    ).fetchone()
    if existing is not None:
        raise AgentError("an agent with this name already exists", status_code=409)

    agent_id = _new_id()
    conn.execute(
        """
        INSERT INTO agents
            (id, org_id, name, description, owner_id, sponsor_id, team_id,
             cost_center, risk_tier, version, lifecycle_state, blueprint)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?)
        """,
        (
            agent_id,
            org_id,
            clean_name,
            description,
            owner_id,
            sponsor_id,
            team_id,
            cost_center,
            risk_tier,
            version,
            blueprint_json,
        ),
    )
    _record_lifecycle(
        conn,
        agent_id=agent_id,
        org_id=org_id,
        from_state=None,
        to_state="draft",
        actor_id=owner_id,
        reason="registered",
    )
    return get_agent(conn, agent_id, org_id=org_id)


def list_agents(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    state: str | None = None,
    query: str | None = None,
) -> list[Agent]:
    filters, params = ["org_id = ?"], [org_id]
    if state is not None:
        if state not in STATES:
            raise AgentError("unknown lifecycle state")
        filters.append("lifecycle_state = ?")
        params.append(state)
    if query:
        filters.append("(LOWER(name) LIKE ? OR LOWER(description) LIKE ?)")
        needle = f"%{query.strip().lower()}%"
        params.extend([needle, needle])
    rows = conn.execute(
        f"SELECT {_AGENT_COLUMNS} FROM agents WHERE "
        + " AND ".join(filters)
        + " ORDER BY created_at DESC, rowid DESC",
        params,
    ).fetchall()
    return [_row_to_agent(row) for row in rows]


def update_agent(
    conn: sqlite3.Connection,
    agent_id: str,
    *,
    org_id: str,
    changes: dict,
) -> Agent:
    """Apply a partial update to the metadata fields (lifecycle is separate)."""

    unknown = set(changes) - _UPDATABLE_FIELDS
    if unknown:
        raise AgentError(f"unknown fields: {', '.join(sorted(unknown))}")
    agent = get_agent(conn, agent_id, org_id=org_id)
    assignments: list[str] = []
    params: list[object] = []
    for field, value in changes.items():
        if field == "name":
            if not isinstance(value, str) or not value.strip():
                raise AgentError("name must not be empty")
            duplicate = conn.execute(
                "SELECT 1 FROM agents WHERE org_id = ? AND name = ? AND id != ?",
                (org_id, value.strip(), agent_id),
            ).fetchone()
            if duplicate is not None:
                raise AgentError(
                    "an agent with this name already exists", status_code=409
                )
            value = value.strip()
        elif field == "owner_id":
            if not isinstance(value, str):
                raise AgentError("owner_id is required")
            _require_org_user(conn, org_id, value, "owner_id")
        elif field == "sponsor_id":
            if value is not None:
                if not isinstance(value, str):
                    raise AgentError("sponsor_id must be a user id or null")
                _require_org_user(conn, org_id, value, "sponsor_id")
        elif field == "team_id":
            if value is not None:
                if not isinstance(value, str):
                    raise AgentError("team_id must be a team id or null")
                _require_org_team(conn, org_id, value)
        elif field == "risk_tier":
            if not isinstance(value, str):
                raise AgentError("risk_tier must be a string")
            _validate_risk_tier(value)
        elif field == "blueprint":
            value = _validate_blueprint(value)
        elif not isinstance(value, str):
            raise AgentError(f"{field} must be a string")
        assignments.append(f"{field} = ?")
        params.append(value)
    if not assignments:
        return agent

    params.extend([agent_id, org_id])
    conn.execute(
        f"UPDATE agents SET {', '.join(assignments)}, updated_at = CURRENT_TIMESTAMP "
        "WHERE id = ? AND org_id = ?",
        params,
    )
    return get_agent(conn, agent_id, org_id=org_id)


def transition_agent(
    conn: sqlite3.Connection,
    agent_id: str,
    *,
    org_id: str,
    to_state: str,
    actor_id: str,
    reason: str = "",
) -> Agent:
    """Move an agent along the lifecycle state machine."""

    if to_state not in STATES:
        raise AgentError(f"unknown lifecycle state: {to_state}")
    agent = get_agent(conn, agent_id, org_id=org_id)
    if to_state not in TRANSITIONS[agent.lifecycle_state]:
        raise AgentError(
            f"cannot transition from {agent.lifecycle_state} to {to_state}",
            status_code=409,
        )
    if to_state == "approved" and actor_id == agent.owner_id:
        raise AgentError(
            "self-approval is not allowed: approver must differ from the owner",
            status_code=403,
        )
    conn.execute(
        "UPDATE agents SET lifecycle_state = ?, updated_at = CURRENT_TIMESTAMP "
        "WHERE id = ? AND org_id = ?",
        (to_state, agent_id, org_id),
    )
    if to_state in ("suspended", "retired"):
        # Machine credentials die with the lifecycle, not with an admin's
        # memory: own tokens AND every delegation touching this agent.
        revoke_agent_tokens_for_agent(
            conn, org_id=org_id, agent_id=agent_id, reason=to_state
        )
        revoke_delegations_for_agent(conn, org_id=org_id, agent_id=agent_id)
    _record_lifecycle(
        conn,
        agent_id=agent_id,
        org_id=org_id,
        from_state=agent.lifecycle_state,
        to_state=to_state,
        actor_id=actor_id,
        reason=reason,
    )
    return get_agent(conn, agent_id, org_id=org_id)


def record_heartbeat(
    conn: sqlite3.Connection,
    agent_id: str,
    *,
    org_id: str,
    capabilities: dict | None = None,
) -> Agent:
    """Runtime liveness ping (A3-1): stamp ``last_seen_at``, store capabilities.

    Heartbeats are operational signals, not governance actions — they update
    the agent row (and feed the inactivity sweep) without touching the audit
    chain. Only an ``active`` agent may beat: a suspended one has already lost
    its credentials, so the 409 here is a belt-and-braces domain check.
    """

    agent = get_agent(conn, agent_id, org_id=org_id)
    if agent.lifecycle_state != "active":
        raise AgentError(
            f"agent is {agent.lifecycle_state}; only active agents heartbeat",
            status_code=409,
        )
    if capabilities is not None and not isinstance(capabilities, dict):
        raise AgentError("capabilities must be a JSON object")
    conn.execute(
        "UPDATE agents SET last_seen_at = CURRENT_TIMESTAMP, "
        "runtime_capabilities = ? WHERE id = ? AND org_id = ?",
        (
            json.dumps(capabilities)
            if capabilities is not None
            else json.dumps(agent.runtime_capabilities or {}),
            agent_id,
            org_id,
        ),
    )
    return get_agent(conn, agent_id, org_id=org_id)


def list_events(
    conn: sqlite3.Connection, agent_id: str, *, org_id: str
) -> list[dict[str, object]]:
    """Newest-first lifecycle history for one org-visible agent."""

    get_agent(conn, agent_id, org_id=org_id)
    rows = conn.execute(
        """
        SELECT id, agent_id, from_state, to_state, actor_id, reason, created_at
        FROM agent_lifecycle_events
        WHERE agent_id = ?
        ORDER BY id DESC
        """,
        (agent_id,),
    ).fetchall()
    keys = (
        "id",
        "agent_id",
        "from_state",
        "to_state",
        "actor_id",
        "reason",
        "created_at",
    )
    return [dict(zip(keys, row, strict=True)) for row in rows]


__all__ = [
    "RISK_TIERS",
    "STATES",
    "TRANSITIONS",
    "Agent",
    "AgentError",
    "get_agent",
    "list_agents",
    "list_events",
    "record_heartbeat",
    "register_agent",
    "transition_agent",
    "update_agent",
]
