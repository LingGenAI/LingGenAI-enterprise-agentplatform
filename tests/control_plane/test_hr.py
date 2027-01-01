"""HR offboarding: one call reclaims sessions, credentials, ownership (W9)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.agent_tokens import issue_agent_token, verify_agent_token
from control_plane.agents import register_agent, transition_agent
from control_plane.delegations import grant_delegation, verify_delegation
from control_plane.hr import HrError, offboard_user
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session, verify_session


@pytest.fixture
def store(tmp_path: Path):
    database = Database(tmp_path / "cp.db")
    database.initialize()
    with database.connect() as conn, conn:
        org = create_organization(conn, "Acme", org_id="org-acme")
        create_user(conn, org, "leaver", user_id="user-leaver")
        create_user(conn, org, "admin", user_id="user-admin")
        create_user(conn, org, "peer", user_id="user-peer")  # approver duty
        create_user(conn, org, "successor", user_id="user-successor")
        assign_role(conn, "user-admin", "builtin:org_admin")
        register_agent(conn, org_id=org, name="Leaver Bot", owner_id="user-leaver")
    return database, "org-acme"


def _activate(conn, name: str, owner: str) -> str:
    row = conn.execute("SELECT id FROM agents WHERE name = ?", (name,)).fetchone()
    for to_state, actor in (
        ("registered", owner),
        ("approved", "user-peer"),
        ("active", owner),
    ):
        transition_agent(conn, row[0], org_id="org-acme", to_state=to_state, actor_id=actor)
    return row[0]


def test_offboard_without_successor_suspends_and_reclaims(store) -> None:
    database, org = store
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    with database.connect() as conn, conn:
        leaver_session = issue_session(
            conn, "user-leaver", idp="local", ttl_seconds=3600
        )
        agent_id = _activate(conn, "Leaver Bot", "user-leaver")
        token = issue_agent_token(
            conn, org_id=org, agent_id=agent_id, issued_by="user-leaver", now=now
        )
        result = offboard_user(conn, org_id=org, user_id="user-leaver", actor_id="user-admin")

    assert result["status"] == "disabled"
    assert result["sessions_closed"] == 1
    assert result["agents_suspended"] == [agent_id]
    assert result["agent_tokens_revoked"] == 1

    with database.connect() as conn:
        assert verify_session(conn, leaver_session.token) is None
        assert verify_agent_token(conn, token.token, now=now) is None
        state = conn.execute(
            "SELECT lifecycle_state, owner_id FROM agents WHERE id = ?",
            (agent_id,),
        ).fetchone()
        assert state[0] == "suspended"
        assert state[1] == "user-leaver"


def test_offboard_with_successor_transfers_ownership(store) -> None:
    database, org = store
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    with database.connect() as conn, conn:
        agent_id = _activate(conn, "Leaver Bot", "user-leaver")
        token = issue_agent_token(
            conn, org_id=org, agent_id=agent_id, issued_by="user-leaver", now=now
        )
        register_agent(
            conn, org_id=org, name="Other Bot", owner_id="user-admin"
        )
        other_id = _activate(conn, "Other Bot", "user-admin")
        delegation = grant_delegation(
            conn, org_id=org, from_agent_id=agent_id, to_agent_id=other_id,
            scope="tool.read", issued_by="user-leaver", now=now,
        )
        result = offboard_user(
            conn, org_id=org, user_id="user-leaver",
            successor_id="user-successor", actor_id="user-admin",
        )

    assert result["agents_transferred"] == [agent_id]
    assert result["agents_suspended"] == []  # transfer keeps it active
    assert result["agent_tokens_revoked"] == 1
    assert result["delegations_revoked"] == 1

    with database.connect() as conn:
        owner = conn.execute(
            "SELECT owner_id, lifecycle_state FROM agents WHERE id = ?",
            (agent_id,),
        ).fetchone()
        assert owner == ("user-successor", "active")
        # Old credentials are dead even though the agent stays active.
        assert verify_agent_token(conn, token.token, now=now) is None
        assert verify_delegation(conn, delegation.token, now=now) is None

        # The successor can issue a fresh token immediately.
        fresh = issue_agent_token(
            conn, org_id=org, agent_id=agent_id, issued_by="user-successor"
        )
        assert verify_agent_token(conn, fresh.token) is not None


def test_offboard_validates_inputs(store) -> None:
    database, org = store
    with database.connect() as conn, conn:
        with pytest.raises(HrError, match="not found"):
            offboard_user(conn, org_id=org, user_id="user-ghost", actor_id="user-admin")
        with pytest.raises(HrError, match="successor must differ"):
            offboard_user(
                conn, org_id=org, user_id="user-leaver",
                successor_id="user-leaver", actor_id="user-admin",
            )
        with pytest.raises(HrError, match="not found"):
            offboard_user(
                conn, org_id=org, user_id="user-leaver",
                successor_id="user-ghost", actor_id="user-admin",
            )
        conn.execute(
            "UPDATE users SET status = 'disabled' WHERE id = 'user-successor'"
        )
    with database.connect() as conn, conn:
        with pytest.raises(HrError, match="successor must be an active user"):
            offboard_user(
                conn, org_id=org, user_id="user-leaver",
                successor_id="user-successor", actor_id="user-admin",
            )


def test_offboard_api_requires_permission_and_scopes_org(store, tmp_path: Path) -> None:
    database, org = store
    del database, org  # the API case runs against its own seeded file
    config = ControlPlaneConfig(database_path=tmp_path / "api.db")
    other = Database(tmp_path / "api.db")
    other.initialize()
    with other.connect() as conn, conn:
        acme = create_organization(conn, "Acme", org_id="org-acme")
        create_user(conn, acme, "leaver", user_id="user-leaver")
        create_user(conn, acme, "admin", user_id="user-admin")
        create_user(conn, acme, "peer", user_id="user-peer")
        create_user(conn, acme, "successor", user_id="user-successor")
        assign_role(conn, "user-admin", "builtin:org_admin")
        register_agent(conn, org_id=acme, name="Leaver Bot", owner_id="user-leaver")
        beta = create_organization(conn, "Beta", org_id="org-beta")
        outsider = create_user(conn, beta, "outsider", user_id="user-outsider")
        assign_role(conn, "user-outsider", "builtin:org_admin")
        tokens = {
            name: issue_session(conn, user_id, idp="local", ttl_seconds=3600).token
            for name, user_id in (
                ("admin", "user-admin"),
                ("leaver", "user-leaver"),
                ("outsider", outsider),
            )
        }
        _activate(conn, "Leaver Bot", "user-leaver")

    with TestClient(create_app(config)) as client:
        headers = {"Authorization": f"Bearer {tokens['leaver']}"}
        denied = client.post("/users/user-leaver/offboard", json={}, headers=headers)
        assert denied.status_code == 403

        cross = client.post(
            "/users/user-leaver/offboard",
            json={},
            headers={"Authorization": f"Bearer {tokens['outsider']}"},
        )
        assert cross.status_code == 404  # not in the caller's org

        done = client.post(
            "/users/user-leaver/offboard",
            json={"successor_id": "user-successor"},
            headers={"Authorization": f"Bearer {tokens['admin']}"},
        )
        assert done.status_code == 200
        body = done.json()
        assert body["status"] == "disabled"
        assert body["agents_transferred"] and body["agents_transferred"][0].startswith("agent_")

        # The leaver's session is gone: their old token no longer works.
        gone = client.post(
            "/users/user-leaver/offboard", json={}, headers=headers
        )
        assert gone.status_code == 401
