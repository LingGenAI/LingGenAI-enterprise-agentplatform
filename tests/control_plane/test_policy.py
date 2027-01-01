"""Policy engine domain: matching, specificity and the closed default (W5)."""

from __future__ import annotations

from pathlib import Path

import pytest

from control_plane.agents import register_agent
from control_plane.database import Database
from control_plane.policy import (
    PolicyError,
    create_rule,
    delete_rule,
    evaluate_policy,
    list_rules,
    set_rule_enabled,
)
from control_plane.rbac import create_organization, create_user


@pytest.fixture
def store(tmp_path: Path):
    database = Database(tmp_path / "cp.db")
    database.initialize()
    with database.connect() as conn, conn:
        create_organization(conn, "Acme", org_id="org-acme")
        create_organization(conn, "Beta", org_id="org-beta")
        create_user(conn, "org-acme", "admin", user_id="user-admin")
        create_user(conn, "org-acme", "owner", user_id="user-owner")
    return database, "org-acme", "org-beta"


def _rule(conn, org: str, name: str, action: str, effect: str, **kwargs):
    return create_rule(
        conn,
        org_id=org,
        name=name,
        action=action,
        effect=effect,
        created_by="user-admin",
        **kwargs,
    )


def test_no_rules_fail_closed_to_block(store) -> None:
    database, org, _beta = store
    with database.connect() as conn:
        decision = evaluate_policy(conn, org_id=org, action="tool.exec")
    assert decision.effect == "block"
    assert decision.rule_id is None
    assert decision.rule_name is None


def test_validation_rejects_bad_patterns_and_effects(store) -> None:
    database, org, _beta = store
    with database.connect() as conn:
        with pytest.raises(PolicyError):
            _rule(conn, org, "bad-effect", "tool.exec", "maybe")
        with pytest.raises(PolicyError):
            _rule(conn, org, "bare-star", "*", "allow")
        with pytest.raises(PolicyError):
            _rule(conn, org, "mid-star", "tool.*.exec", "allow")
        with pytest.raises(PolicyError):
            _rule(conn, org, "  ", "tool.exec", "allow")
        with pytest.raises(PolicyError):
            evaluate_policy(conn, org_id=org, action="  ")
        assert list_rules(conn, org_id=org) == []


def test_exact_beats_prefix_and_resource_specificity(store) -> None:
    database, org, _beta = store
    with database.connect() as conn, conn:
        _rule(conn, org, "wide", "tool.*", "allow")
        _rule(conn, org, "narrow", "tool.exec", "ask")
    with database.connect() as conn:
        decision = evaluate_policy(conn, org_id=org, action="tool.exec")
        assert (decision.effect, decision.rule_name) == ("ask", "narrow")
        other = evaluate_policy(conn, org_id=org, action="tool.read")
        assert (other.effect, other.rule_name) == ("allow", "wide")

    with database.connect() as conn, conn:
        _rule(conn, org, "res-exact", "tool.exec", "block", resource="repo:acme")
    with database.connect() as conn:
        pinned = evaluate_policy(conn, org_id=org, action="tool.exec", resource="repo:acme")
        assert (pinned.effect, pinned.rule_name) == ("block", "res-exact")
        elsewhere = evaluate_policy(conn, org_id=org, action="tool.exec", resource="repo:other")
        assert (elsewhere.effect, elsewhere.rule_name) == ("ask", "narrow")
        # A request without a resource only matches wildcard-resource rules.
        unrouted = evaluate_policy(conn, org_id=org, action="tool.exec")
        assert (unrouted.effect, unrouted.rule_name) == ("ask", "narrow")


def test_ties_resolve_to_earliest_rule_and_disabled_rules_skip(store) -> None:
    database, org, _beta = store
    with database.connect() as conn, conn:
        first = _rule(conn, org, "first", "tool.*", "allow")
        _rule(conn, org, "second", "tool.*", "block")
    with database.connect() as conn:
        decision = evaluate_policy(conn, org_id=org, action="tool.write")
        assert decision.rule_id == first.id

    with database.connect() as conn, conn:
        set_rule_enabled(conn, first.id, org_id=org, enabled=False)
    with database.connect() as conn:
        switched = evaluate_policy(conn, org_id=org, action="tool.write")
        assert (switched.effect, switched.rule_name) == ("block", "second")


def test_rules_are_org_scoped(store) -> None:
    database, org, beta = store
    with database.connect() as conn, conn:
        _rule(conn, org, "shared-name", "tool.*", "allow")
        # The same rule name is legal in another org: uniqueness is per-org.
        _rule(conn, beta, "shared-name", "tool.exec", "block")
    with database.connect() as conn:
        assert evaluate_policy(conn, org_id=beta, action="tool.exec").effect == "block"
        assert evaluate_policy(conn, org_id=beta, action="tool.other").effect == "block"
        assert len(list_rules(conn, org_id=beta)) == 1


def test_delete_rule(store) -> None:
    database, org, _beta = store
    with database.connect() as conn, conn:
        rule = _rule(conn, org, "gone", "tool.*", "allow")
        assert delete_rule(conn, rule.id, org_id=org)
        assert not delete_rule(conn, rule.id, org_id=org)
    with database.connect() as conn:
        assert evaluate_policy(conn, org_id=org, action="tool.exec").effect == "block"


def _register_agent(conn, org: str, name: str) -> str:
    register_agent(conn, org_id=org, name=name, owner_id="user-owner")
    return conn.execute(
        "SELECT id FROM agents WHERE name = ?", (name,)
    ).fetchone()[0]


def test_agent_scoped_rules_override_org_level(store) -> None:
    """W22: an agent-scoped match wins outright; no match falls back."""

    database, org, _beta = store
    with database.connect() as conn, conn:
        alpha = _register_agent(conn, org, "Alpha Bot")
        bravo = _register_agent(conn, org, "Bravo Bot")
        _rule(conn, org, "org-wide", "tool.*", "allow")
        _rule(conn, org, "alpha-exec", "tool.exec", "block", agent_id=alpha)
        _rule(conn, org, "alpha-broad", "tool.exec*", "ask", agent_id=alpha)
    with database.connect() as conn:
        # A scoped EXACT action beats the scoped prefix within the agent level.
        scoped = evaluate_policy(conn, org_id=org, action="tool.exec", agent_id=alpha)
        assert (scoped.effect, scoped.rule_name) == ("block", "alpha-exec")
        # Another agent sees only the org level.
        other = evaluate_policy(conn, org_id=org, action="tool.exec", agent_id=bravo)
        assert (other.effect, other.rule_name) == ("allow", "org-wide")
        # A scoped match on a DIFFERENT action falls back to the org level.
        fallback = evaluate_policy(conn, org_id=org, action="tool.read", agent_id=alpha)
        assert (fallback.effect, fallback.rule_name) == ("allow", "org-wide")
        # Without an agent_id the org level answers (original behaviour).
        plain = evaluate_policy(conn, org_id=org, action="tool.exec")
        assert (plain.effect, plain.rule_name) == ("allow", "org-wide")
        # The prefix-scoped rule still exact-matches within its own level.
        prefix = evaluate_policy(
            conn, org_id=org, action="tool.execute", agent_id=alpha
        )
        assert (prefix.effect, prefix.rule_name) == ("ask", "alpha-broad")


def test_agent_scoped_rule_creation_validates_and_names_clash(store) -> None:
    database, org, beta = store
    with database.connect() as conn, conn:
        alpha = _register_agent(conn, org, "Alpha Bot")
        create_user(conn, beta, "owner", user_id="user-beta-owner")
        register_agent(
            conn, org_id=beta, name="Beta Bot", owner_id="user-beta-owner"
        )
        beta_agent = conn.execute(
            "SELECT id FROM agents WHERE name = 'Beta Bot' AND org_id = ?",
            (beta,),
        ).fetchone()[0]
        # A foreign-org agent is refused with 404 shape.
        with pytest.raises(PolicyError, match="agent not found"):
            _rule(conn, org, "cross-org", "tool.*", "allow", agent_id=beta_agent)
        with pytest.raises(PolicyError, match="agent not found"):
            _rule(conn, org, "missing", "tool.*", "allow", agent_id="agent_x")
        # Name uniqueness is per-org regardless of scope.
        _rule(conn, org, "shared", "tool.*", "allow")
        with pytest.raises(PolicyError, match="already exists"):
            _rule(conn, org, "shared", "tool.exec", "block", agent_id=alpha)
        # The created rule round-trips its agent_id through list_rules.
        _rule(conn, org, "scoped-ok", "tool.exec", "block", agent_id=alpha)
    with database.connect() as conn:
        listed = {rule.name: rule for rule in list_rules(conn, org_id=org)}
        assert listed["scoped-ok"].agent_id == alpha
        assert listed["shared"].agent_id is None


def test_agent_scoped_both_levels_missing_still_blocks(store) -> None:
    database, org, _beta = store
    with database.connect() as conn, conn:
        alpha = _register_agent(conn, org, "Alpha Bot")
        _rule(conn, org, "org-read", "tool.read", "allow")
        _rule(conn, org, "alpha-write", "tool.write", "block", agent_id=alpha)
    with database.connect() as conn:
        decision = evaluate_policy(conn, org_id=org, action="tool.deploy", agent_id=alpha)
        assert decision.effect == "block"
        assert decision.rule_name is None  # fail-closed, no rule hit at all
