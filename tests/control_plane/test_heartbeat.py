"""Agent heartbeat: liveness channel, capability report, sweep coupling (W12)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.agent_activity import sweep_inactive_agents
from control_plane.agent_tokens import issue_agent_token, verify_agent_token
from control_plane.managed import upsert_managed_settings
from control_plane.agents import (
    AgentError,
    get_agent,
    record_heartbeat,
    register_agent,
    transition_agent,
)
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session


@pytest.fixture
def store(tmp_path: Path):
    database = Database(tmp_path / "cp.db")
    database.initialize()
    with database.connect() as conn, conn:
        org = create_organization(conn, "Acme", org_id="org-acme")
        create_user(conn, org, "owner", user_id="user-owner")
        create_user(conn, org, "peer", user_id="user-peer")
        create_user(conn, org, "admin", user_id="user-admin")
        assign_role(conn, "user-admin", "builtin:org_admin")
        register_agent(conn, org_id=org, name="Ops Bot", owner_id="user-owner")
        row = conn.execute("SELECT id FROM agents WHERE name = 'Ops Bot'").fetchone()
        for to_state, actor in (
            ("registered", "user-owner"),
            ("approved", "user-peer"),
            ("active", "user-owner"),
        ):
            transition_agent(conn, row[0], org_id=org, to_state=to_state, actor_id=actor)
    return database, "org-acme", row[0]


def _agent_id(database: Database, name: str = "Ops Bot") -> str:
    with database.connect() as conn:
        return conn.execute("SELECT id FROM agents WHERE name = ?", (name,)).fetchone()[0]


def test_record_heartbeat_stamps_liveness_and_capabilities(store) -> None:
    database, org, agent_id = store
    with database.connect() as conn, conn:
        agent = record_heartbeat(
            conn,
            agent_id,
            org_id=org,
            capabilities={"models": ["gpt-x", "claude-4"], "version": "1.2.0"},
        )
        assert agent.last_seen_at is not None
        assert agent.runtime_capabilities == {"models": ["gpt-x", "claude-4"], "version": "1.2.0"}
        # A second beat without capabilities keeps the stored report.
        again = record_heartbeat(conn, agent_id, org_id=org)
        assert again.runtime_capabilities == agent.runtime_capabilities
        assert again.last_seen_at is not None
        with pytest.raises(AgentError, match="must be a JSON object"):
            record_heartbeat(conn, agent_id, org_id=org, capabilities=["not", "a", "dict"])

    with database.connect() as conn, conn:
        transition_agent(
            conn, agent_id, org_id=org, to_state="suspended", actor_id="user-admin"
        )
    with database.connect() as conn, conn:
        with pytest.raises(AgentError, match="only active agents heartbeat"):
            record_heartbeat(conn, agent_id, org_id=org)


def test_heartbeat_api_is_the_machine_channel(store, tmp_path: Path) -> None:
    database, org, agent_id = store
    del database, org
    config = ControlPlaneConfig(database_path=tmp_path / "cp.db")
    with TestClient(create_app(config)) as client:
        with Database(config.database_path).connect() as conn, conn:
            token = issue_agent_token(
                conn, org_id="org-acme", agent_id=agent_id, issued_by="user-owner"
            ).token
            session = issue_session(conn, "user-admin", idp="local", ttl_seconds=3600).token

        # Sessions are refused: heartbeat belongs to the runtime's token.
        via_session = client.post(
            f"/agents/{agent_id}/heartbeat",
            json={"capabilities": {"models": ["gpt-x"]}},
            headers={"Authorization": f"Bearer {session}"},
        )
        assert via_session.status_code == 401

        accepted = client.post(
            f"/agents/{agent_id}/heartbeat",
            json={"capabilities": {"models": ["gpt-x"], "version": "0.9"}},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert accepted.status_code == 200, accepted.text
        body = accepted.json()
        assert body["agent_id"] == agent_id
        assert body["lifecycle_state"] == "active"
        assert body["runtime_capabilities"]["models"] == ["gpt-x"]

        # The self channel derives the agent from the token alone.
        self_beat = client.post(
            "/agents/self/heartbeat",
            json={},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert self_beat.status_code == 200
        assert self_beat.json()["agent_id"] == agent_id

        # A beats-for-someone-else attempt is refused.
        other = client.post(
            "/agents/agent_missing/heartbeat",
            json={},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert other.status_code == 403

        # Suspension revokes the token: the runtime learns via 401.
        client.post(
            f"/agents/{agent_id}/transition",
            json={"to_state": "suspended"},
            headers={"Authorization": f"Bearer {session}"},
        )
        dead = client.post(
            "/agents/self/heartbeat",
            json={},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert dead.status_code == 401
        with Database(config.database_path).connect() as conn:
            assert verify_agent_token(conn, token) is None


def test_locked_tools_self_api_serves_the_org_lock(store, tmp_path: Path) -> None:
    """W20: the machine channel answers the org lock for the gate pre-check."""

    _database, _org, agent_id = store
    config = ControlPlaneConfig(database_path=tmp_path / "cp.db")
    with TestClient(create_app(config)) as client:
        with Database(config.database_path).connect() as conn, conn:
            token = issue_agent_token(
                conn, org_id="org-acme", agent_id=agent_id, issued_by="user-owner"
            ).token
            session = issue_session(conn, "user-admin", idp="local", ttl_seconds=3600).token
            upsert_managed_settings(
                conn, org_id="org-acme", actor_id="user-admin",
                locked_tools=["Read", "Grep"],
            )

        assert client.get("/agents/self/locked-tools").status_code == 401

        via_agent = client.get(
            "/agents/self/locked-tools", headers={"Authorization": f"Bearer {token}"}
        )
        assert via_agent.status_code == 200
        assert via_agent.json() == {
            "locked_tools": ["Read", "Grep"],
            "max_runtime_mode": "",  # W29: unset ceiling rides along
        }

        # A session of the same org reads the same answer (org-scoped, not secret).
        via_session = client.get(
            "/agents/self/locked-tools", headers={"Authorization": f"Bearer {session}"}
        )
        assert via_session.status_code == 200
        assert via_session.json() == {
            "locked_tools": ["Read", "Grep"],
            "max_runtime_mode": "",
        }

        # Clearing the lock empties the machine answer too.
        with Database(config.database_path).connect() as conn, conn:
            upsert_managed_settings(
                conn, org_id="org-acme", actor_id="user-admin", locked_tools=[],
            )
        cleared = client.get(
            "/agents/self/locked-tools", headers={"Authorization": f"Bearer {token}"}
        )
        assert cleared.json() == {"locked_tools": [], "max_runtime_mode": ""}


def test_heartbeat_feeds_the_inactivity_sweep(store) -> None:
    database, org, agent_id = store
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    with database.connect() as conn, conn:
        # No token use, no usage: only a stale heartbeat keeps it alive.
        conn.execute(
            "UPDATE agents SET created_at = ?, last_seen_at = ? WHERE id = ?",
            (
                (now - timedelta(days=100)).isoformat(),
                (now - timedelta(days=40)).isoformat(),
                agent_id,
            ),
        )
        result = sweep_inactive_agents(conn, warn_days=30, suspend_days=90, now=now)
        assert result["warned"] == [agent_id]  # heartbeat counts as activity
        assert result["suspended"] == []

    with database.connect() as conn, conn:
        # An even staler heartbeat pushes it into the suspend band.
        conn.execute(
            "UPDATE agents SET last_seen_at = ? WHERE id = ?",
            ((now - timedelta(days=120)).isoformat(), agent_id),
        )
        result = sweep_inactive_agents(conn, warn_days=30, suspend_days=90, now=now)
        assert result["suspended"] == [agent_id]
        assert get_agent(conn, agent_id, org_id=org).lifecycle_state == "suspended"
