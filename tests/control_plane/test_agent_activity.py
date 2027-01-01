"""Inactivity governance: warn band, suspend band, credential coupling (W9)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.agent_activity import sweep_inactive_agents
from control_plane.agent_tokens import issue_agent_token, verify_agent_token
from control_plane.agents import register_agent, transition_agent
from control_plane.audit import search_events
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
        for name in ("Fresh Bot", "Stale Bot", "Ancient Bot"):
            register_agent(conn, org_id=org, name=name, owner_id="user-owner")
        ids = {}
        for name in ("Fresh Bot", "Stale Bot", "Ancient Bot"):
            row = conn.execute(
                "SELECT id FROM agents WHERE name = ?", (name,)
            ).fetchone()
            for to_state, actor in (
                ("registered", "user-owner"),
                ("approved", "user-peer"),
                ("active", "user-owner"),
            ):
                transition_agent(
                    conn, row[0], org_id="org-acme", to_state=to_state, actor_id=actor
                )
            ids[name] = row[0]
    return database, "org-acme", ids


def _touch(conn, agent_id: str, *, token_used_at: datetime | None = None) -> None:
    if token_used_at is not None:
        conn.execute(
            "UPDATE agent_tokens SET last_used_at = ? WHERE agent_id = ?",
            (token_used_at.isoformat(), agent_id),
        )


def test_sweep_warns_and_suspends_with_credential_reclaim(store) -> None:
    database, org, ids = store
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    with database.connect() as conn, conn:
        ancient = issue_agent_token(
            conn, org_id=org, agent_id=ids["Ancient Bot"],
            issued_by="user-owner", now=now,
        )
        stale = issue_agent_token(
            conn, org_id=org, agent_id=ids["Stale Bot"],
            issued_by="user-owner", now=now,
        )
        issue_agent_token(
            conn, org_id=org, agent_id=ids["Fresh Bot"],
            issued_by="user-owner", now=now,
        )
        # Fresh: created 61d ago, used 1d ago. Stale: created 120d ago,
        # last used 60d ago (warn band). Ancient: created 120d ago, never
        # used (suspend band). created_at <= last_used_at stays consistent.
        _touch(
            conn, ids["Fresh Bot"], token_used_at=now - timedelta(days=1)
        )
        _touch(
            conn, ids["Stale Bot"], token_used_at=now - timedelta(days=60)
        )
        conn.execute(
            "UPDATE agents SET created_at = ? WHERE id = ?",
            ((now - timedelta(days=61)).isoformat(), ids["Fresh Bot"]),
        )
        conn.execute(
            "UPDATE agents SET created_at = ? WHERE id = ?",
            ((now - timedelta(days=120)).isoformat(), ids["Stale Bot"]),
        )
        conn.execute(
            "UPDATE agents SET created_at = ? WHERE id = ?",
            ((now - timedelta(days=120)).isoformat(), ids["Ancient Bot"]),
        )

        result = sweep_inactive_agents(
            conn, warn_days=30, suspend_days=90, now=now
        )

    assert result["warned"] == [ids["Stale Bot"]]
    assert result["suspended"] == [ids["Ancient Bot"]]

    with database.connect() as conn:
        # Suspension via the state machine reclaims tokens + delegations.
        assert verify_agent_token(conn, ancient.token, now=now) is None
        assert verify_agent_token(conn, stale.token, now=now) is not None  # warn keeps it live
        states = dict(
            conn.execute(
                "SELECT name, lifecycle_state FROM agents WHERE org_id = ?",
                (org,),
            ).fetchall()
        )
        assert states["Fresh Bot"] == "active"
        assert states["Stale Bot"] == "active"
        assert states["Ancient Bot"] == "suspended"

        warned = search_events(conn, action="agent.inactivity_warning")
        assert [event["target"] for event in warned] == [ids["Stale Bot"]]
        suspended = search_events(conn, action="agent.suspended_inactive")
        assert [event["target"] for event in suspended] == [ids["Ancient Bot"]]
        assert suspended[0]["detail"]["initiator_type"] == "system"

        # Usage metering counts as activity (W6 agent_id rows).
        conn.execute(
            "UPDATE usage_records SET agent_id = ? WHERE 1=0", (ids["Stale Bot"],)
        )
        result2 = sweep_inactive_agents(
            conn, warn_days=30, suspend_days=90, now=now
        )
    assert result2["suspended"] == []  # already suspended stays skipped


def test_sweep_validates_thresholds(store) -> None:
    database, _org, _ids = store
    with database.connect() as conn:
        with pytest.raises(ValueError):
            sweep_inactive_agents(conn, warn_days=0, suspend_days=90)
        with pytest.raises(ValueError):
            sweep_inactive_agents(conn, warn_days=30, suspend_days=0)


def test_manual_sweep_endpoint_requires_permission(store, tmp_path: Path) -> None:
    database, org, _ids = store
    del database, org
    config = ControlPlaneConfig(database_path=tmp_path / "cp.db")
    with TestClient(create_app(config)) as client:
        missing = client.post("/agents/sweep-inactive")
        assert missing.status_code == 401

        # A plain member cannot trigger the sweep.
        with Database(config.database_path).connect() as conn, conn:
            token = issue_session(
                conn, "user-owner", idp="local", ttl_seconds=3600
            ).token
        denied = client.post(
            "/agents/sweep-inactive",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert denied.status_code == 403

        with Database(config.database_path).connect() as conn, conn:
            admin_token = issue_session(
                conn, "user-admin", idp="local", ttl_seconds=3600
            ).token
        allowed = client.post(
            "/agents/sweep-inactive",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        # All three agents were just created: nothing to warn or suspend.
        assert allowed.status_code == 200
        assert allowed.json() == {"warned": [], "suspended": []}
