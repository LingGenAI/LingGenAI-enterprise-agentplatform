"""HR lifecycle hooks: offboarding a user cleanly reclaims their agents (A2-1).

One call must leave nothing usable behind: the user's sessions die, every
agent they own loses its machine credentials (tokens AND both directions of
every delegation — the W5/W8 revocation coupling), active agents either move
to a named successor or are suspended, and the user account is disabled.
Each step lands in the audit chain so the exit is provable.
"""

from __future__ import annotations

import sqlite3

from .agent_tokens import revoke_agent_tokens_for_agent
from .agents import transition_agent
from .audit import record_event
from .delegations import revoke_delegations_for_agent


class HrError(Exception):
    """An offboarding refusal safe to surface to the client."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _require_org_user(conn: sqlite3.Connection, org_id: str, user_id: str, role: str) -> None:
    row = conn.execute(
        "SELECT 1 FROM users WHERE id = ? AND org_id = ?", (user_id, org_id)
    ).fetchone()
    if row is None:
        raise HrError(f"{role} user not found in this organization", status_code=404)


def offboard_user(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    user_id: str,
    successor_id: str | None = None,
    actor_id: str,
) -> dict:
    """Reclaim everything a departing user can still use. Caller commits.

    With ``successor_id`` every owned agent is transferred (audit
    ``agent.owner_transferred``); without one the ACTIVE agents are suspended
    through the state machine (which also revokes their credentials), while
    non-active agents stay parked — they hold no live credentials anyway.
    """

    _require_org_user(conn, org_id, user_id, "departing")
    if successor_id is not None:
        if successor_id == user_id:
            raise HrError("successor must differ from the departing user")
        _require_org_user(conn, org_id, successor_id, "successor")
        successor_status = conn.execute(
            "SELECT status FROM users WHERE id = ?", (successor_id,)
        ).fetchone()[0]
        if successor_status != "active":
            raise HrError("successor must be an active user", status_code=409)

    sessions = conn.execute(
        "SELECT COUNT(*) FROM sessions WHERE user_id = ?", (user_id,)
    ).fetchone()[0]
    conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))

    owned = conn.execute(
        "SELECT id, name, lifecycle_state FROM agents WHERE owner_id = ? AND org_id = ?",
        (user_id, org_id),
    ).fetchall()

    transferred: list[str] = []
    suspended: list[str] = []
    parked: list[str] = []
    revoked_tokens = 0
    revoked_delegations = 0
    for agent_id, name, state in owned:
        revoked_tokens += revoke_agent_tokens_for_agent(
            conn, org_id=org_id, agent_id=agent_id
        )
        revoked_delegations += revoke_delegations_for_agent(
            conn, org_id=org_id, agent_id=agent_id
        )
        if successor_id is not None:
            conn.execute(
                "UPDATE agents SET owner_id = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND org_id = ?",
                (successor_id, agent_id, org_id),
            )
            transferred.append(agent_id)
            record_event(
                conn,
                action="agent.owner_transferred",
                actor_id=actor_id,
                org_id=org_id,
                target=agent_id,
                detail={"name": name, "from_owner": user_id, "to_owner": successor_id},
            )
        elif state == "active":
            transition_agent(
                conn, agent_id, org_id=org_id, to_state="suspended", actor_id=actor_id
            )
            suspended.append(agent_id)
        else:
            # draft/registered/approved/already-suspended: no live credentials,
            # and the state machine has no legal jump to suspended from there.
            parked.append(agent_id)

    conn.execute("UPDATE users SET status = 'disabled' WHERE id = ?", (user_id,))
    record_event(
        conn,
        action="user.offboarded",
        actor_id=actor_id,
        org_id=org_id,
        target=user_id,
        detail={
            "successor_id": successor_id,
            "sessions_closed": sessions,
            "agents_transferred": len(transferred),
            "agents_suspended": len(suspended),
            "agents_parked": len(parked),
            "agent_tokens_revoked": revoked_tokens,
            "delegations_revoked": revoked_delegations,
        },
        initiator_type="user",
        initiator_id=actor_id,
    )
    return {
        "user_id": user_id,
        "status": "disabled",
        "successor_id": successor_id,
        "sessions_closed": sessions,
        "agents_transferred": transferred,
        "agents_suspended": suspended,
        "agents_parked": parked,
        "agent_tokens_revoked": revoked_tokens,
        "delegations_revoked": revoked_delegations,
    }


__all__ = ["HrError", "offboard_user"]
