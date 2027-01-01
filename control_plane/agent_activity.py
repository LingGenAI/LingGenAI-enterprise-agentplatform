"""Inactivity governance for registered agents (A2-2).

An agent's last activity is the newest of: a token use (``last_used_at``),
a metered request (``usage_records.ts`` where ``agent_id`` is set), falling
back to ``created_at``. Past ``warn_days`` the sweep writes a reminder audit
event; past ``suspend_days`` the agent goes through the normal ``suspended``
transition — which already revokes its tokens and both directions of its
delegations (W5/W8 coupling), so nothing else is needed here.

The sweep runs on the app's background loop and is safe to call by hand;
one failing pass never stops the loop (callers wrap it, trial-sweeper style).
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

from .agents import transition_agent
from .audit import record_event
from .notifications import notify_agent_governance

#: Recorded as the acting principal in lifecycle/audit rows.
SWEEPER_ACTOR = "system:agent_activity_sweeper"

_LAST_ACTIVITY_SQL = """
    SELECT a.id, a.name, a.org_id, a.owner_id,
           max(
             COALESCE((SELECT MAX(t.last_used_at) FROM agent_tokens t
                       WHERE t.agent_id = a.id AND t.last_used_at IS NOT NULL), ''),
             COALESCE((SELECT MAX(u.ts) FROM usage_records u
                       WHERE u.agent_id = a.id), ''),
             COALESCE(a.last_seen_at, ''),
             a.created_at
           ) AS last_active
    FROM agents a
    WHERE a.lifecycle_state = 'active'
    ORDER BY a.created_at
"""


def sweep_inactive_agents(
    conn: sqlite3.Connection,
    *,
    warn_days: int,
    suspend_days: int,
    org_id: str | None = None,
    now: datetime | None = None,
) -> dict:
    """One pass: warn the stale, suspend the stale-enough. Caller commits.

    Reminder events are emitted per sweep for every agent in the warn band
    (a daily/weekly loop makes them periodic, not duplicated noise).
    """

    if warn_days <= 0 or suspend_days <= 0:
        raise ValueError("warn_days and suspend_days must be positive")
    moment = now or datetime.now(UTC)
    rows = conn.execute(_LAST_ACTIVITY_SQL).fetchall()
    warned: list[str] = []
    suspended: list[str] = []
    for agent_id, name, agent_org, owner_id, last_active in rows:
        if org_id is not None and agent_org != org_id:
            continue
        last = datetime.fromisoformat(last_active)
        if last.tzinfo is None:
            last = last.replace(tzinfo=UTC)
        idle = moment - last
        if idle <= timedelta(days=warn_days):
            continue
        if idle > timedelta(days=suspend_days):
            # The state-machine transition revokes tokens + delegations.
            transition_agent(
                conn,
                agent_id,
                org_id=agent_org,
                to_state="suspended",
                actor_id=SWEEPER_ACTOR,
                reason=f"inactive for {idle.days} days",
            )
            record_event(
                conn,
                action="agent.suspended_inactive",
                actor_id=None,
                org_id=agent_org,
                target=agent_id,
                detail={"name": name, "idle_days": idle.days},
                initiator_type="system",
                initiator_id="agent_activity_sweeper",
            )
            notify_agent_governance(
                conn,
                org_id=agent_org,
                agent_id=agent_id,
                owner_id=owner_id,
                kind="agent.suspended_inactive",
                title=f"智能体「{name}」已因 {idle.days} 天无活动被挂起",
                detail={"name": name, "idle_days": idle.days},
            )
            suspended.append(agent_id)
            continue
        record_event(
            conn,
            action="agent.inactivity_warning",
            actor_id=None,
            org_id=agent_org,
            target=agent_id,
            detail={"name": name, "idle_days": idle.days},
            initiator_type="system",
            initiator_id="agent_activity_sweeper",
        )
        notify_agent_governance(
            conn,
            org_id=agent_org,
            agent_id=agent_id,
            owner_id=owner_id,
            kind="agent.inactivity_warning",
            title=f"智能体「{name}」已 {idle.days} 天无活动",
            detail={"name": name, "idle_days": idle.days},
        )
        warned.append(agent_id)
    return {"warned": warned, "suspended": suspended}


__all__ = ["SWEEPER_ACTOR", "sweep_inactive_agents"]
