"""Managed org limits (A3-2 v1): defaults, tightening, clamping (W11)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.agent_tokens import (
    MAX_TTL_SECONDS,
    issue_agent_token,
    verify_agent_token,
)
from control_plane.agents import register_agent, transition_agent
from control_plane.audit import search_events
from control_plane.delegations import grant_delegation, verify_delegation
from control_plane.managed import (
    effective_locked_tools,
    effective_max_runtime_mode,
    HARD_MAX_TTL_SECONDS,
    ManagedSettingsError,
    get_managed_settings,
    upsert_managed_settings,
)
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session


@pytest.fixture
def store(tmp_path: Path):
    db_path = tmp_path / "cp.db"
    database = Database(db_path)
    database.initialize()
    with database.connect() as conn, conn:
        org = create_organization(conn, "Acme", org_id="org-acme")
        create_user(conn, org, "owner", user_id="user-owner")
        create_user(conn, org, "peer", user_id="user-peer")
        create_user(conn, org, "admin", user_id="user-admin")
        assign_role(conn, "user-admin", "builtin:org_admin")
        register_agent(conn, org_id=org, name="A Bot", owner_id="user-owner")
        register_agent(conn, org_id=org, name="B Bot", owner_id="user-owner")
        for name in ("A Bot", "B Bot"):
            agent = conn.execute(
                "SELECT id FROM agents WHERE name = ?", (name,)
            ).fetchone()
            for to_state, actor in (
                ("registered", "user-owner"),
                ("approved", "user-peer"),
                ("active", "user-owner"),
            ):
                transition_agent(
                    conn, agent[0], org_id=org, to_state=to_state, actor_id=actor
                )
        a_id, b_id = (
            conn.execute("SELECT id FROM agents WHERE name = ?", (name,)).fetchone()[0]
            for name in ("A Bot", "B Bot")
        )
    return database, db_path, "org-acme", a_id, b_id


def test_defaults_and_validation(store) -> None:
    database, _db_path, org, _a, _b = store
    with database.connect() as conn:
        # No row: the hard default, unconfigured, nothing locked.
        assert get_managed_settings(conn, org) == {
            "agent_token_max_ttl": HARD_MAX_TTL_SECONDS,
            "delegation_max_ttl": HARD_MAX_TTL_SECONDS,
            "locked_tools": [],
            "max_runtime_mode": "",
            "configured": False,
        }

    with database.connect() as conn, conn:
        with pytest.raises(ManagedSettingsError, match="at least one setting"):
            upsert_managed_settings(conn, org_id=org, actor_id="user-admin")
        for bad in (0, -1, HARD_MAX_TTL_SECONDS + 1, 3601):
            with pytest.raises(ManagedSettingsError, match="only tighten"):
                upsert_managed_settings(
                    conn, org_id=org, actor_id="user-admin",
                    agent_token_max_ttl=bad,
                )
        effective = upsert_managed_settings(
            conn, org_id=org, actor_id="user-admin",
            agent_token_max_ttl=600, delegation_max_ttl=300,
        )
        assert effective == {
            "agent_token_max_ttl": 600,
            "delegation_max_ttl": 300,
            "locked_tools": [],
            "max_runtime_mode": "",
            "configured": True,
        }
        events = search_events(conn, action="managed_settings.updated")
        assert events and events[0]["detail"]["changes"] == {
            "agent_token_max_ttl": 600, "delegation_max_ttl": 300,
        }

    # Partial update keeps the other limit; defaults are NOT restored.
    with database.connect() as conn, conn:
        upsert_managed_settings(
            conn, org_id=org, actor_id="user-admin", delegation_max_ttl=120,
        )
    with database.connect() as conn:
        current = get_managed_settings(conn, org)
        assert current["agent_token_max_ttl"] == 600
        assert current["delegation_max_ttl"] == 120


def test_clamping_tightens_new_credentials(store) -> None:
    database, _db_path, org, a_id, b_id = store
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    with database.connect() as conn, conn:
        upsert_managed_settings(
            conn, org_id=org, actor_id="user-admin",
            agent_token_max_ttl=600, delegation_max_ttl=300,
        )

        token = issue_agent_token(
            conn, org_id=org, agent_id=a_id, issued_by="user-owner",
            ttl_seconds=MAX_TTL_SECONDS, now=now,
        )
        # Clamped: one hour shrinks to ten minutes.
        assert (token.expires_at - now).total_seconds() == 600

        delegation = grant_delegation(
            conn, org_id=org, from_agent_id=a_id, to_agent_id=b_id,
            scope="tool.read", issued_by="user-owner",
            ttl_seconds=MAX_TTL_SECONDS, now=now,
        )
        assert (delegation.expires_at - now).total_seconds() == 300

        # Hard ceiling still rejects instead of clamping.
        with pytest.raises(Exception, match="ttl_seconds"):
            issue_agent_token(
                conn, org_id=org, agent_id=a_id, issued_by="user-owner",
                ttl_seconds=HARD_MAX_TTL_SECONDS + 1,
            )

        # Existing credentials keep their original expiry (only new ones clamp).
        assert verify_agent_token(conn, token.token, now=now) is not None
        assert (
            verify_agent_token(
                conn, token.token, now=now.replace(minute=10, second=1)
            )
            is None  # expired at the tightened boundary
        )
        assert verify_delegation(conn, delegation.token, now=now) is not None


def test_managed_settings_api_and_permissions(store) -> None:
    _database, db_path, _org, a_id, _b = store
    config = ControlPlaneConfig(database_path=db_path)
    with TestClient(create_app(config)) as client:
        # Unauthenticated and plain members are refused.
        assert client.get("/managed-settings").status_code == 401
        with Database(config.database_path).connect() as conn, conn:
            plain = issue_session(
                conn, "user-owner", idp="local", ttl_seconds=3600
            ).token
            admin = issue_session(
                conn, "user-admin", idp="local", ttl_seconds=3600
            ).token
        assert (
            client.get(
                "/managed-settings", headers={"Authorization": f"Bearer {plain}"}
            ).status_code
            == 403
        )

        # Default view before any configuration.
        view = client.get(
            "/managed-settings", headers={"Authorization": f"Bearer {admin}"}
        ).json()
        assert view["configured"] is False
        assert view["agent_token_max_ttl"] == HARD_MAX_TTL_SECONDS
        assert view["defaults"]["delegation_max_ttl"] == HARD_MAX_TTL_SECONDS

        # Tighten, then observe clamped issuance through the real API.
        put = client.put(
            "/managed-settings",
            json={"agent_token_max_ttl": 600},
            headers={"Authorization": f"Bearer {admin}"},
        )
        assert put.status_code == 200
        assert put.json()["agent_token_max_ttl"] == 600
        assert put.json()["delegation_max_ttl"] == HARD_MAX_TTL_SECONDS

        bad = client.put(
            "/managed-settings",
            json={"agent_token_max_ttl": 9999},
            headers={"Authorization": f"Bearer {admin}"},
        )
        assert bad.status_code == 400
        assert "only tighten" in bad.json()["detail"]

        token = client.post(
            f"/agents/{a_id}/tokens",
            json={"ttl_seconds": 3600},
            headers={"Authorization": f"Bearer {admin}"},
        )
        assert token.status_code == 201
        # The stored span sits 600s ahead of issued_at, not 3600s.
        with Database(config.database_path).connect() as conn:
            stored = conn.execute(
                "SELECT issued_at, expires_at FROM agent_tokens WHERE id = ?",
                (token.json()["id"],),
            ).fetchone()
        span = (
            datetime.fromisoformat(stored[1]) - datetime.fromisoformat(stored[0])
        ).total_seconds()
        assert span == 600


def test_locked_tools_lock_clears_and_is_validated(store) -> None:
    database, _db_path, org, _a, _b = store
    with database.connect() as conn:
        assert effective_locked_tools(conn, org) is None  # nothing locked

    with database.connect() as conn, conn:
        effective = upsert_managed_settings(
            conn, org_id=org, actor_id="user-admin",
            locked_tools=["Read", "Grep", "Read"],  # deduplicated
        )
    assert effective["locked_tools"] == ["Read", "Grep"]
    with database.connect() as conn:
        assert effective_locked_tools(conn, org) == ["Read", "Grep"]

    # A TTL-only partial update keeps the lock (partial-update semantics).
    with database.connect() as conn, conn:
        upsert_managed_settings(
            conn, org_id=org, actor_id="user-admin", agent_token_max_ttl=120,
        )
    with database.connect() as conn:
        assert effective_locked_tools(conn, org) == ["Read", "Grep"]

    # An empty list clears the lock.
    with database.connect() as conn, conn:
        upsert_managed_settings(
            conn, org_id=org, actor_id="user-admin", locked_tools=[],
        )
    with database.connect() as conn:
        assert get_managed_settings(conn, org)["locked_tools"] == []
        assert effective_locked_tools(conn, org) is None

    # Validation: non-list and empty entries are refused.
    with database.connect() as conn, conn:
        with pytest.raises(ManagedSettingsError, match="must be a list"):
            upsert_managed_settings(
                conn, org_id=org, actor_id="user-admin", locked_tools="Read",
            )
        with pytest.raises(ManagedSettingsError, match="non-empty strings"):
            upsert_managed_settings(
                conn, org_id=org, actor_id="user-admin", locked_tools=["Read", "  "],
            )
        events = search_events(conn, action="managed_settings.updated")
        assert any(
            "locked_tools" in event["detail"]["changes"] for event in events
        )


def test_max_runtime_mode_roundtrip_and_validation(store) -> None:
    """W29: the mode ceiling stores, survives partial updates, clears."""

    database, _db_path, org, _a, _b = store
    with database.connect() as conn:
        assert effective_max_runtime_mode(conn, org) is None  # unset

    with database.connect() as conn, conn:
        effective = upsert_managed_settings(
            conn, org_id=org, actor_id="user-admin",
            max_runtime_mode="acceptEdits",
        )
    assert effective["max_runtime_mode"] == "acceptEdits"
    with database.connect() as conn:
        assert effective_max_runtime_mode(conn, org) == "acceptEdits"

    # A TTL-only update keeps the ceiling (partial-update semantics).
    with database.connect() as conn, conn:
        upsert_managed_settings(
            conn, org_id=org, actor_id="user-admin", agent_token_max_ttl=120,
        )
    with database.connect() as conn:
        assert effective_max_runtime_mode(conn, org) == "acceptEdits"

    # An empty string clears the ceiling.
    with database.connect() as conn, conn:
        upsert_managed_settings(
            conn, org_id=org, actor_id="user-admin", max_runtime_mode="",
        )
    with database.connect() as conn:
        assert effective_max_runtime_mode(conn, org) is None

    # Validation: unknown modes and non-strings are refused.
    with database.connect() as conn, conn:
        with pytest.raises(ManagedSettingsError, match="max_runtime_mode must be"):
            upsert_managed_settings(
                conn, org_id=org, actor_id="user-admin",
                max_runtime_mode="plan",
            )
        with pytest.raises(ManagedSettingsError, match="max_runtime_mode must be"):
            upsert_managed_settings(
                conn, org_id=org, actor_id="user-admin", max_runtime_mode="super",
            )
        events = search_events(conn, action="managed_settings.updated")
        assert any(
            "max_runtime_mode" in event["detail"]["changes"] for event in events
        )


def test_managed_settings_api_locked_tools(store) -> None:
    _database, db_path, _org, _a, _b = store
    config = ControlPlaneConfig(database_path=db_path)
    with Database(db_path).connect() as conn, conn:
        admin = issue_session(
            conn, "user-admin", idp="local", ttl_seconds=3600
        ).token
    with TestClient(create_app(config)) as client:
        put = client.put(
            "/managed-settings",
            json={"locked_tools": ["Read", "Bash"]},
            headers={"Authorization": f"Bearer {admin}"},
        )
        assert put.status_code == 200
        assert put.json()["locked_tools"] == ["Read", "Bash"]

        view = client.get(
            "/managed-settings", headers={"Authorization": f"Bearer {admin}"}
        ).json()
        assert view["locked_tools"] == ["Read", "Bash"]

        bad = client.put(
            "/managed-settings",
            json={"locked_tools": ["Read", ""]},
            headers={"Authorization": f"Bearer {admin}"},
        )
        assert bad.status_code == 400
        assert "locked_tools" in bad.json()["detail"]
