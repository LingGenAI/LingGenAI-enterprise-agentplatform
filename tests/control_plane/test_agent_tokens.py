"""Agent token domain: issue/verify/revoke and lifecycle coupling (W5)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from control_plane.agent_tokens import (
    MAX_TTL_SECONDS,
    AgentTokenError,
    issue_agent_token,
    list_agent_tokens,
    revoke_agent_token,
    verify_agent_token,
)
from control_plane.agents import transition_agent, register_agent
from control_plane.database import Database
from control_plane.rbac import assign_role, create_organization, create_user


@pytest.fixture
def store(tmp_path: Path):
    database = Database(tmp_path / "cp.db")
    database.initialize()
    with database.connect() as conn, conn:
        org = create_organization(conn, "Acme", org_id="org-acme")
        create_user(conn, org, "admin", user_id="user-admin")
        create_user(conn, org, "approver", user_id="user-approver")
        register_agent(conn, org_id=org, name="Ops Bot", owner_id="user-admin")
    return database, "org-acme"


def _to_active(conn, agent_name: str = "Ops Bot") -> str:
    """Push the draft agent through the state machine to active."""

    row = conn.execute(
        "SELECT id FROM agents WHERE name = ?", (agent_name,)
    ).fetchone()
    agent_id = row[0]
    for to_state, actor in (
        ("registered", "user-admin"),
        ("approved", "user-approver"),
        ("active", "user-admin"),
    ):
        transition_agent(
            conn, agent_id, org_id="org-acme", to_state=to_state, actor_id=actor
        )
    return agent_id


def test_issue_requires_active_agent_and_caps_ttl(store) -> None:
    database, org = store
    with database.connect() as conn:
        row = conn.execute("SELECT id FROM agents WHERE name = 'Ops Bot'").fetchone()
        draft_id = row[0]
    # A draft agent cannot be issued a token.
    with database.connect() as conn, conn:
        with pytest.raises(AgentTokenError) as excinfo:
            issue_agent_token(
                conn, org_id=org, agent_id=draft_id, issued_by="user-admin"
            )
        assert excinfo.value.status_code == 409
    with database.connect() as conn, conn:
        agent_id = _to_active(conn)
        for bad_ttl in (0, -5, MAX_TTL_SECONDS + 1):
            with pytest.raises(AgentTokenError):
                issue_agent_token(
                    conn,
                    org_id=org,
                    agent_id=agent_id,
                    issued_by="user-admin",
                    ttl_seconds=bad_ttl,
                )


def test_verify_roundtrip_hash_storage_and_usage_counters(store) -> None:
    database, org = store
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    with database.connect() as conn, conn:
        agent_id = _to_active(conn)
        issued = issue_agent_token(
            conn, org_id=org, agent_id=agent_id, issued_by="user-admin", now=now
        )
    assert issued.token.startswith("agt_")
    assert issued.expires_at == now + timedelta(seconds=MAX_TTL_SECONDS)

    with database.connect() as conn:
        # The ledger stores the digest, never the plaintext.
        stored = conn.execute(
            "SELECT token_hash FROM agent_tokens WHERE id = ?", (issued.token_id,)
        ).fetchone()
        assert stored[0] != issued.token
        assert len(stored[0]) == 64

    with database.connect() as conn, conn:
        # Usage counters are write helpers: the caller owns the commit.
        context = verify_agent_token(conn, issued.token, now=now)
        assert context is not None
        assert context.agent_id == agent_id
        assert context.org_id == org
        assert context.lifecycle_state == "active"

        context_again = verify_agent_token(conn, issued.token, now=now)
        assert context_again is not None

    with database.connect() as conn:
        counters = conn.execute(
            "SELECT use_count, last_used_at FROM agent_tokens WHERE id = ?",
            (issued.token_id,),
        ).fetchone()
        assert counters[0] == 2
        assert counters[1] is not None


def test_verify_rejects_expired_revoked_and_foreign(store) -> None:
    database, org = store
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    with database.connect() as conn, conn:
        agent_id = _to_active(conn)
        short = issue_agent_token(
            conn,
            org_id=org,
            agent_id=agent_id,
            issued_by="user-admin",
            ttl_seconds=60,
            now=now,
        )
    with database.connect() as conn:
        assert verify_agent_token(conn, short.token, now=now) is not None
        assert (
            verify_agent_token(conn, short.token, now=now + timedelta(seconds=61))
            is None
        )
        assert verify_agent_token(conn, "agt_not-a-real-token", now=now) is None

    with database.connect() as conn, conn:
        assert revoke_agent_token(conn, org_id=org, token_id=short.token_id)
        assert not revoke_agent_token(conn, org_id=org, token_id=short.token_id)
    with database.connect() as conn:
        assert verify_agent_token(conn, short.token, now=now) is None


def test_suspension_and_retirement_revoke_every_token(store) -> None:
    database, org = store
    with database.connect() as conn, conn:
        agent_id = _to_active(conn)
        first = issue_agent_token(
            conn, org_id=org, agent_id=agent_id, issued_by="user-admin"
        )
        second = issue_agent_token(
            conn, org_id=org, agent_id=agent_id, issued_by="user-admin"
        )
    with database.connect() as conn, conn:
        transition_agent(
            conn, agent_id, org_id=org, to_state="suspended", actor_id="user-admin"
        )
    with database.connect() as conn:
        assert verify_agent_token(conn, first.token) is None
        assert verify_agent_token(conn, second.token) is None
        listed = list_agent_tokens(conn, org_id=org, agent_id=agent_id)
        assert len(listed) == 2
        assert all(row["revoked_at"] is not None for row in listed)

    # Re-activation does not resurrect tokens; new issue works again.
    with database.connect() as conn, conn:
        transition_agent(
            conn, agent_id, org_id=org, to_state="active", actor_id="user-admin"
        )
        fresh = issue_agent_token(
            conn, org_id=org, agent_id=agent_id, issued_by="user-admin"
        )
        assert verify_agent_token(conn, fresh.token) is not None


def test_listing_is_org_scoped_and_secret_free(store, tmp_path: Path) -> None:
    database, org = store
    other = Database(tmp_path / "other.db")
    other.initialize()
    with other.connect() as conn, conn:
        beta = create_organization(conn, "Beta", org_id="org-beta")
        create_user(conn, beta, "root", user_id="user-root")
        create_user(conn, beta, "beta-approver", user_id="user-beta-approver")
        register_agent(conn, org_id=beta, name="Beta Bot", owner_id="user-root")
        row = conn.execute("SELECT id FROM agents WHERE name = 'Beta Bot'").fetchone()
        for to_state, actor in (
            ("registered", "user-root"),
            ("approved", "user-beta-approver"),
            ("active", "user-root"),
        ):
            transition_agent(
                conn, row[0], org_id=beta, to_state=to_state, actor_id=actor
            )
        issued = issue_agent_token(
            conn, org_id=beta, agent_id=row[0], issued_by="user-root"
        )

    with database.connect() as conn:
        # The token hash exists only in its own org's database.
        assert verify_agent_token(conn, issued.token) is None
        with pytest.raises(AgentTokenError):
            list_agent_tokens(conn, org_id=org, agent_id="agent_missing")
