"""Delegation (OBO) domain: grant/verify/revoke and lifecycle coupling (W8)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from control_plane.agents import register_agent, transition_agent
from control_plane.database import Database
from control_plane.delegations import (
    MAX_DEPTH,
    MAX_TTL_SECONDS,
    DelegationError,
    grant_delegation,
    list_delegations,
    revoke_delegation,
    verify_delegation,
)
from control_plane.rbac import create_organization, create_user


@pytest.fixture
def store(tmp_path: Path):
    database = Database(tmp_path / "cp.db")
    database.initialize()
    with database.connect() as conn, conn:
        org = create_organization(conn, "Acme", org_id="org-acme")
        create_user(conn, org, "owner", user_id="user-owner")
        create_user(conn, org, "peer", user_id="user-peer")
        for name in ("Alpha Bot", "Bravo Bot"):
            register_agent(conn, org_id=org, name=name, owner_id="user-owner")
        for name in ("Alpha Bot", "Bravo Bot"):
            agent = conn.execute(
                "SELECT id FROM agents WHERE name = ?", (name,)
            ).fetchone()
            for to_state, actor in (
                ("registered", "user-owner"),
                ("approved", "user-peer"),  # separation of duties
                ("active", "user-owner"),
            ):
                transition_agent(
                    conn, agent[0], org_id=org, to_state=to_state, actor_id=actor
                )
        alpha, bravo = (
            conn.execute("SELECT id FROM agents WHERE name = ?", (name,)).fetchone()[0]
            for name in ("Alpha Bot", "Bravo Bot")
        )
    return database, "org-acme", alpha, bravo


def test_grant_requires_two_distinct_active_agents(store) -> None:
    database, org, alpha, bravo = store
    with database.connect() as conn, conn:
        with pytest.raises(DelegationError, match="cannot delegate to itself"):
            grant_delegation(
                conn, org_id=org, from_agent_id=alpha, to_agent_id=alpha,
                scope="tool.*", issued_by="user-owner",
            )
        with pytest.raises(DelegationError, match="ttl_seconds"):
            grant_delegation(
                conn, org_id=org, from_agent_id=alpha, to_agent_id=bravo,
                scope="tool.*", issued_by="user-owner",
                ttl_seconds=MAX_TTL_SECONDS + 1,
            )
        with pytest.raises(DelegationError, match="scope"):
            grant_delegation(
                conn, org_id=org, from_agent_id=alpha, to_agent_id=bravo,
                scope="tool.*.exec", issued_by="user-owner",
            )
        with pytest.raises(DelegationError, match="not found"):
            grant_delegation(
                conn, org_id=org, from_agent_id="agent_missing", to_agent_id=bravo,
                scope="tool.*", issued_by="user-owner",
            )

        # A suspended agent can neither delegate nor receive.
        transition_agent(
            conn, bravo, org_id=org, to_state="suspended", actor_id="user-owner"
        )
        with pytest.raises(DelegationError, match="receiving agent is suspended"):
            grant_delegation(
                conn, org_id=org, from_agent_id=alpha, to_agent_id=bravo,
                scope="tool.*", issued_by="user-owner",
            )
        transition_agent(
            conn, bravo, org_id=org, to_state="active", actor_id="user-owner"
        )


def test_verify_roundtrip_digest_storage_and_counters(store) -> None:
    database, org, alpha, bravo = store
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    with database.connect() as conn, conn:
        granted = grant_delegation(
            conn, org_id=org, from_agent_id=alpha, to_agent_id=bravo,
            scope="tool.write", issued_by="user-owner", now=now,
        )
    assert granted.token.startswith("dlgt_")
    assert granted.scope == "tool.write"

    with database.connect() as conn:
        stored = conn.execute(
            "SELECT token_hash FROM agent_delegations WHERE id = ?",
            (granted.delegation_id,),
        ).fetchone()
        assert stored[0] != granted.token  # digest, never plaintext

    with database.connect() as conn, conn:
        context = verify_delegation(conn, granted.token, now=now)
        assert context is not None
        assert context.from_agent_id == alpha
        assert context.to_agent_id == bravo
        assert context.scope == "tool.write"

    with database.connect() as conn:
        counter = conn.execute(
            "SELECT use_count FROM agent_delegations WHERE id = ?",
            (granted.delegation_id,),
        ).fetchone()
        assert counter[0] == 1


def test_verify_rejects_expired_revoked_and_stale_sides(store) -> None:
    database, org, alpha, bravo = store
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    with database.connect() as conn, conn:
        granted = grant_delegation(
            conn, org_id=org, from_agent_id=alpha, to_agent_id=bravo,
            scope="tool.*", issued_by="user-owner", ttl_seconds=60, now=now,
        )

    with database.connect() as conn:
        assert (
            verify_delegation(conn, granted.token, now=now + timedelta(seconds=61))
            is None
        )
        assert verify_delegation(conn, "dlgt_made-up-token", now=now) is None

    # Either side going stale kills the delegation immediately.
    with database.connect() as conn, conn:
        transition_agent(
            conn, alpha, org_id=org, to_state="suspended", actor_id="user-owner"
        )
    with database.connect() as conn:
        assert verify_delegation(conn, granted.token, now=now) is None

    # And an explicit revoke: idempotent, list reflects both directions.
    with database.connect() as conn, conn:
        transition_agent(
            conn, alpha, org_id=org, to_state="active", actor_id="user-owner"
        )
        second = grant_delegation(
            conn, org_id=org, from_agent_id=bravo, to_agent_id=alpha,
            scope="tool.read", issued_by="user-owner", now=now,
        )
        assert revoke_delegation(conn, org_id=org, delegation_id=second.delegation_id)
        assert not revoke_delegation(conn, org_id=org, delegation_id=second.delegation_id)
        listed = list_delegations(conn, org_id=org, agent_id=alpha)
        assert len(listed) == 2  # one granted by alpha, one to alpha
        assert all("token" not in row and "token_hash" not in row for row in listed)
    with database.connect() as conn:
        assert verify_delegation(conn, second.token, now=now) is None


def _register_active(conn, org: str, name: str, owner: str = "user-owner") -> str:
    register_agent(conn, org_id=org, name=name, owner_id=owner)
    agent_id = conn.execute(
        "SELECT id FROM agents WHERE name = ?", (name,)
    ).fetchone()[0]
    for to_state, actor in (
        ("registered", "user-owner"),
        ("approved", "user-peer"),
        ("active", "user-owner"),
    ):
        transition_agent(conn, agent_id, org_id=org, to_state=to_state, actor_id=actor)
    return agent_id


def test_chain_grant_and_verify_walk_the_parent_links(store) -> None:
    """W21: A→B→C — a live chain resolves with the full history attached."""

    database, org, alpha, bravo = store
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    with database.connect() as conn, conn:
        charlie = _register_active(conn, org, "Charlie Bot")

        root = grant_delegation(
            conn, org_id=org, from_agent_id=alpha, to_agent_id=bravo,
            scope="tool.*", issued_by="user-owner", ttl_seconds=3600, now=now,
        )
        child = grant_delegation(
            conn, org_id=org, from_agent_id=bravo, to_agent_id=charlie,
            scope="tool.read*", issued_by="user-owner",
            parent_delegation_id=root.delegation_id, now=now,
        )
        grandchild = grant_delegation(
            conn, org_id=org, from_agent_id=charlie, to_agent_id=alpha,
            scope="tool.read", issued_by="user-owner",
            parent_delegation_id=child.delegation_id, now=now,
        )
    assert child.delegation_id != root.delegation_id
    with database.connect() as conn:
        context = verify_delegation(conn, grandchild.token, now=now)
        assert context is not None
        assert context.agent_chain == (alpha, bravo, charlie)
        assert context.scopes == ("tool.*", "tool.read*", "tool.read")
        # The plain (single-hop) view still answers for the root.
        root_ctx = verify_delegation(conn, root.token, now=now)
        assert root_ctx is not None
        assert root_ctx.agent_chain == (alpha,)
        assert root_ctx.scopes == ("tool.*",)
        # list reports parent links and depths.
        listed = list_delegations(conn, org_id=org, agent_id=charlie)
        by_id = {row["id"]: row for row in listed}
        assert by_id[child.delegation_id]["parent_delegation_id"] == root.delegation_id
        assert by_id[child.delegation_id]["depth"] == 2
        assert by_id[grandchild.delegation_id]["depth"] == 3
        # The root itself is one hop (checked on the delegator's list).
        alpha_rows = list_delegations(conn, org_id=org, agent_id=alpha)
        alpha_by_id = {row["id"]: row for row in alpha_rows}
        assert alpha_by_id[root.delegation_id]["depth"] == 1


def test_chain_grant_guardrails(store) -> None:
    """W21: re-grants only chain off a live parent's trustee, narrowed."""

    database, org, alpha, bravo = store
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    with database.connect() as conn, conn:
        charlie = _register_active(conn, org, "Charlie Bot")
        root = grant_delegation(
            conn, org_id=org, from_agent_id=alpha, to_agent_id=bravo,
            scope="tool.read*", issued_by="user-owner",
            ttl_seconds=120, now=now,
        )

        # The ROOT's delegator is not the parent's trustee.
        with pytest.raises(DelegationError, match="only the parent's trustee"):
            grant_delegation(
                conn, org_id=org, from_agent_id=alpha, to_agent_id=charlie,
                scope="tool.read", issued_by="user-owner",
                parent_delegation_id=root.delegation_id, now=now,
            )
        # Scope must NARROW the parent, not widen or sidestep it.
        with pytest.raises(DelegationError, match="narrow"):
            grant_delegation(
                conn, org_id=org, from_agent_id=bravo, to_agent_id=charlie,
                scope="tool.*", issued_by="user-owner",
                parent_delegation_id=root.delegation_id, now=now,
            )
        with pytest.raises(DelegationError, match="narrow"):
            grant_delegation(
                conn, org_id=org, from_agent_id=bravo, to_agent_id=charlie,
                scope="tool.write", issued_by="user-owner",
                parent_delegation_id=root.delegation_id, now=now,
            )
        # A missing parent is a 404-shaped refusal.
        with pytest.raises(DelegationError, match="parent delegation not found"):
            grant_delegation(
                conn, org_id=org, from_agent_id=bravo, to_agent_id=charlie,
                scope="tool.read", issued_by="user-owner",
                parent_delegation_id="dlgt_missing", now=now,
            )
        # Depth ceiling: root(1) → child(2) → grandchild(3) is fine, one
        # more hop is over MAX_DEPTH.
        child = grant_delegation(
            conn, org_id=org, from_agent_id=bravo, to_agent_id=charlie,
            scope="tool.read", issued_by="user-owner",
            parent_delegation_id=root.delegation_id, now=now,
        )
        grandchild = grant_delegation(
            conn, org_id=org, from_agent_id=charlie, to_agent_id=alpha,
            scope="tool.read", issued_by="user-owner",
            parent_delegation_id=child.delegation_id, now=now,
        )
        assert grandchild is not None
        with pytest.raises(DelegationError, match="exceeds depth"):
            grant_delegation(
                conn, org_id=org, from_agent_id=alpha, to_agent_id=bravo,
                scope="tool.read", issued_by="user-owner",
                parent_delegation_id=grandchild.delegation_id, now=now,
            )


def test_chain_child_expires_no_later_than_parent(store) -> None:
    database, org, alpha, bravo = store
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    with database.connect() as conn, conn:
        charlie = _register_active(conn, org, "Charlie Bot")
        root = grant_delegation(
            conn, org_id=org, from_agent_id=alpha, to_agent_id=bravo,
            scope="tool.*", issued_by="user-owner",
            ttl_seconds=120, now=now,
        )
        child = grant_delegation(
            conn, org_id=org, from_agent_id=bravo, to_agent_id=charlie,
            scope="tool.read", issued_by="user-owner",
            ttl_seconds=3600,  # asks for an hour; parent lives 2 minutes
            parent_delegation_id=root.delegation_id, now=now,
        )
    assert child.expires_at == root.expires_at  # clamped to the parent's end


def test_chain_verification_fails_closed_on_any_dead_hop(store) -> None:
    """W21: a revoked or suspended MIDDLE hop kills the whole chain below."""

    database, org, alpha, bravo = store
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    with database.connect() as conn, conn:
        charlie = _register_active(conn, org, "Charlie Bot")
        root = grant_delegation(
            conn, org_id=org, from_agent_id=alpha, to_agent_id=bravo,
            scope="tool.*", issued_by="user-owner", ttl_seconds=3600, now=now,
        )
        child = grant_delegation(
            conn, org_id=org, from_agent_id=bravo, to_agent_id=charlie,
            scope="tool.read*", issued_by="user-owner",
            parent_delegation_id=root.delegation_id, now=now,
        )
        assert verify_delegation(conn, child.token, now=now) is not None

    # The parent's DELEGATION row is revoked directly.
    with database.connect() as conn, conn:
        assert revoke_delegation(conn, org_id=org, delegation_id=root.delegation_id)
    with database.connect() as conn:
        assert verify_delegation(conn, child.token, now=now) is None

    # Re-grant, then suspend the middle AGENT (bravo): the child dies too.
    with database.connect() as conn, conn:
        root2 = grant_delegation(
            conn, org_id=org, from_agent_id=alpha, to_agent_id=bravo,
            scope="tool.*", issued_by="user-owner", ttl_seconds=3600, now=now,
        )
        child2 = grant_delegation(
            conn, org_id=org, from_agent_id=bravo, to_agent_id=charlie,
            scope="tool.read*", issued_by="user-owner",
            parent_delegation_id=root2.delegation_id, now=now,
        )
    with database.connect() as conn, conn:
        transition_agent(
            conn, bravo, org_id=org, to_state="suspended", actor_id="user-owner"
        )
    with database.connect() as conn:
        assert verify_delegation(conn, child2.token, now=now) is None
        assert verify_delegation(conn, root2.token, now=now) is None

    # An expired parent kills the child lazily as well.
    with database.connect() as conn, conn:
        transition_agent(
            conn, bravo, org_id=org, to_state="active", actor_id="user-owner"
        )
        short_root = grant_delegation(
            conn, org_id=org, from_agent_id=alpha, to_agent_id=bravo,
            scope="tool.*", issued_by="user-owner", ttl_seconds=60, now=now,
        )
        long_child = grant_delegation(
            conn, org_id=org, from_agent_id=bravo, to_agent_id=charlie,
            scope="tool.read", issued_by="user-owner",
            parent_delegation_id=short_root.delegation_id,
            ttl_seconds=3600,  # clamped to the parent's 60s anyway
            now=now,
        )
    with database.connect() as conn:
        later = now + timedelta(seconds=61)
        assert verify_delegation(conn, long_child.token, now=later) is None
        assert verify_delegation(conn, short_root.token, now=later) is None
        assert verify_delegation(conn, long_child.token, now=now) is not None
