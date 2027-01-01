"""Agent-token and policy HTTP API (Track W W5): auth matrix and fail-closed."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # W36: token issuance is rate-limited in-process — start each test
    # with clean windows so suites never starve each other.
    from control_plane.rate_limit import reset as _reset_windows

    _reset_windows()
    root = tmp_path / ".hermes"
    root.mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(root))
    config = ControlPlaneConfig(database_path=tmp_path / "cp.db")
    database = Database(config.database_path)
    database.initialize()
    with database.connect() as conn, conn:
        acme = create_organization(conn, "Acme", org_id="org-acme")
        beta = create_organization(conn, "Beta", org_id="org-beta")
        admin = create_user(conn, acme, "admin", user_id="user-admin")
        approver = create_user(conn, acme, "approver", user_id="user-approver")
        plain = create_user(conn, acme, "plain", user_id="user-plain")
        outsider = create_user(conn, beta, "outsider", user_id="user-outsider")
        assign_role(conn, admin, "builtin:org_admin")
        assign_role(conn, approver, "builtin:org_admin")
        assign_role(conn, outsider, "builtin:org_admin")
        tokens = {
            name: issue_session(conn, user_id, idp="local", ttl_seconds=3600).token
            for name, user_id in (
                ("admin", admin),
                ("approver", approver),
                ("plain", plain),
                ("outsider", outsider),
            )
        }
    yield config, tokens
    _reset_windows()


def _auth(tokens, name: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens[name]}"}


def _activate_agent(client: TestClient, tokens, name: str = "Ops Bot") -> str:
    """Create a roster agent and push it to active via the API.

    The owner (admin) registers the agent; a separate approver performs the
    ``approved`` transition — the separation of duties the API enforces.
    """

    created = client.post(
        "/agents", json={"name": name}, headers=_auth(tokens, "admin")
    )
    assert created.status_code == 201
    agent_id = created.json()["id"]
    for to_state, who in (
        ("registered", "admin"),
        ("approved", "approver"),
        ("active", "admin"),
    ):
        response = client.post(
            f"/agents/{agent_id}/transition",
            json={"to_state": to_state},
            headers=_auth(tokens, who),
        )
        assert response.status_code == 200, response.text
    return agent_id


def test_token_issue_requires_permission_and_active_agent(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        agent_id = _activate_agent(client, tokens)

        # plain member: 403; draft-state agent would 409 (not exercised here).
        denied = client.post(
            f"/agents/{agent_id}/tokens", json={}, headers=_auth(tokens, "plain")
        )
        assert denied.status_code == 403

        issued = client.post(
            f"/agents/{agent_id}/tokens", json={}, headers=_auth(tokens, "admin")
        )
        assert issued.status_code == 201
        body = issued.json()
        assert body["token"].startswith("agt_")
        assert body["agent_id"] == agent_id

        # Cross-org issue is a 404: Beta's admin cannot see Acme's agent.
        assert (
            client.post(
                f"/agents/{agent_id}/tokens", json={}, headers=_auth(tokens, "outsider")
            ).status_code
            == 404
        )

        # The list view never echoes the plaintext; the second issue differs.
        listed = client.get(
            f"/agents/{agent_id}/tokens", headers=_auth(tokens, "admin")
        )
        assert listed.status_code == 200
        rows = listed.json()["tokens"]
        assert len(rows) == 1
        assert "token" not in rows[0]
        assert "token_hash" not in rows[0]
        assert rows[0]["key_hint"] == body["token"][-4:]


def test_revoke_is_immediate_and_idempotent(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        agent_id = _activate_agent(client, tokens)
        body = client.post(
            f"/agents/{agent_id}/tokens", json={}, headers=_auth(tokens, "admin")
        ).json()

        revoked = client.post(
            f"/agents/tokens/{body['id']}/revoke", headers=_auth(tokens, "admin")
        )
        assert revoked.status_code == 200
        assert revoked.json() == {"revoked": True}
        assert (
            client.post(
                f"/agents/tokens/{body['id']}/revoke", headers=_auth(tokens, "admin")
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/agents/tokens/{body['id']}/revoke",
                headers=_auth(tokens, "outsider"),
            ).status_code
            == 404
        )

        # A revoked token authenticates nowhere: evaluate rejects it.
        evaluate = client.post(
            "/policy/evaluate",
            json={"action": "tool.exec"},
            headers={"Authorization": f"Bearer {body['token']}"},
        )
        assert evaluate.status_code == 401


def test_evaluate_session_path_and_rule_crud(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        agent_id = _activate_agent(client, tokens)

        # No rules: every action fails closed, including unknown ones.
        closed = client.post(
            "/policy/evaluate",
            json={"action": "tool.exec", "agent_id": agent_id},
            headers=_auth(tokens, "plain"),
        )
        assert closed.status_code == 200
        assert closed.json()["effect"] == "block"
        assert closed.json()["rule_id"] is None

        # Rule writes need policy.manage (org_admin only).
        assert (
            client.post(
                "/policy/rules",
                json={"name": "allow-tools", "action": "tool.*", "effect": "allow"},
                headers=_auth(tokens, "plain"),
            ).status_code
            == 403
        )
        created = client.post(
            "/policy/rules",
            json={"name": "allow-tools", "action": "tool.*", "effect": "allow"},
            headers=_auth(tokens, "admin"),
        )
        assert created.status_code == 201
        assert created.json()["enabled"] is True

        opened = client.post(
            "/policy/evaluate",
            json={"action": "tool.exec", "agent_id": agent_id},
            headers=_auth(tokens, "plain"),
        )
        assert opened.status_code == 200
        assert opened.json()["effect"] == "allow"

        # Toggling off re-closes; deleting the rule restores block.
        rule_id = created.json()["id"]
        toggled = client.patch(
            f"/policy/rules/{rule_id}", json={"enabled": False},
            headers=_auth(tokens, "admin"),
        )
        assert toggled.status_code == 200
        assert toggled.json()["enabled"] is False
        blocked = client.post(
            "/policy/evaluate",
            json={"action": "tool.exec", "agent_id": agent_id},
            headers=_auth(tokens, "plain"),
        )
        assert blocked.json()["effect"] == "block"

        assert (
            client.delete(
                f"/policy/rules/{rule_id}", headers=_auth(tokens, "admin")
            ).status_code
            == 200
        )
        assert (
            client.delete(
                f"/policy/rules/{rule_id}", headers=_auth(tokens, "admin")
            ).status_code
            == 404
        )

        # Cross-org: Beta's admin cannot read Acme's (empty) rule set or its own
        # missing rule; rules stay org-local.
        beta_rules = client.get("/policy/rules", headers=_auth(tokens, "outsider"))
        assert beta_rules.status_code == 200
        assert beta_rules.json()["rules"] == []


def test_agent_token_can_only_evaluate_its_own_agent(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        agent_a = _activate_agent(client, tokens, "Alpha Bot")
        agent_b = _activate_agent(client, tokens, "Bravo Bot")

        token_a = client.post(
            f"/agents/{agent_a}/tokens", json={}, headers=_auth(tokens, "admin")
        ).json()

        # Its own agent: policy applies (still closed with no rules).
        own = client.post(
            "/policy/evaluate",
            json={"action": "tool.exec"},
            headers={"Authorization": f"Bearer {token_a['token']}"},
        )
        assert own.status_code == 200
        assert own.json()["agent_id"] == agent_a
        assert own.json()["effect"] == "block"

        # Probing another agent id with A's token is a 403, not a decision.
        probe = client.post(
            "/policy/evaluate",
            json={"action": "tool.exec", "agent_id": agent_b},
            headers={"Authorization": f"Bearer {token_a['token']}"},
        )
        assert probe.status_code == 403

        # A session may evaluate any agent in its org; a foreign agent is 404.
        assert (
            client.post(
                "/policy/evaluate",
                json={"action": "tool.exec", "agent_id": agent_b},
                headers=_auth(tokens, "plain"),
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/policy/evaluate",
                json={"action": "tool.exec", "agent_id": "agent_missing"},
                headers=_auth(tokens, "plain"),
            ).status_code
            == 404
        )


def test_suspend_via_api_kills_the_tokens(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        agent_id = _activate_agent(client, tokens)
        body = client.post(
            f"/agents/{agent_id}/tokens", json={}, headers=_auth(tokens, "admin")
        ).json()

        suspended = client.post(
            f"/agents/{agent_id}/transition",
            json={"to_state": "suspended"},
            headers=_auth(tokens, "admin"),
        )
        assert suspended.status_code == 200

        evaluate = client.post(
            "/policy/evaluate",
            json={"action": "tool.exec"},
            headers={"Authorization": f"Bearer {body['token']}"},
        )
        assert evaluate.status_code == 401
        listed = client.get(
            f"/agents/{agent_id}/tokens", headers=_auth(tokens, "admin")
        ).json()["tokens"]
        assert listed[0]["revoked_at"] is not None


def _rule(client, tokens, **body) -> dict:
    created = client.post(
        "/policy/rules", json=body, headers=_auth(tokens, "admin")
    )
    assert created.status_code == 201, created.text
    return created.json()


def _agent_token(client, tokens, agent_id: str) -> str:
    issued = client.post(
        f"/agents/{agent_id}/tokens", json={}, headers=_auth(tokens, "admin")
    )
    assert issued.status_code == 201
    return issued.json()["token"]


def test_enforce_allow_block_and_audit_initiators(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        agent_id = _activate_agent(client, tokens)
        _rule(client, tokens, name="allow-read", action="tool.read", effect="allow")
        _rule(client, tokens, name="block-exec", action="tool.exec", effect="block")

        # allow -> 200 with the rule that hit.
        allowed = client.post(
            "/policy/enforce",
            json={"action": "tool.read", "agent_id": agent_id},
            headers=_auth(tokens, "plain"),
        )
        assert allowed.status_code == 200
        assert allowed.json()["effect"] == "allow"
        assert allowed.json()["rule_name"] == "allow-read"

        # block -> 403 naming the rule (fail-closed verdict, not a bare 403).
        blocked = client.post(
            "/policy/enforce",
            json={"action": "tool.exec", "agent_id": agent_id},
            headers=_auth(tokens, "plain"),
        )
        assert blocked.status_code == 403
        assert blocked.json()["detail"]["effect"] == "block"
        assert blocked.json()["detail"]["rule_name"] == "block-exec"

        # The gate needs to know which agent it is acting for.
        anonymous = client.post(
            "/policy/enforce",
            json={"action": "tool.read"},
            headers=_auth(tokens, "plain"),
        )
        assert anonymous.status_code == 400

        # Every verdict lands in the audit chain with the initiator fields.
        config_db = Database(config.database_path)
        with config_db.connect() as conn:
            events = [
                e for e in _search(conn, action="policy.enforced")
                if e["detail"].get("action") == "tool.read"
            ]
            assert events and events[0]["detail"]["initiator_type"] == "user"
            assert events[0]["detail"]["rule_hit"] is not None


def _search(conn, **params):
    from control_plane.audit import search_events

    return search_events(conn, **params)


def test_enforce_ask_fails_closed_without_flow_then_requests_approval(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        agent_id = _activate_agent(client, tokens)
        _rule(client, tokens, name="ask-write", action="tool.write", effect="ask")

        # ask + no flow: the action NEVER silently passes — 403.
        closed = client.post(
            "/policy/enforce",
            json={"action": "tool.write", "agent_id": agent_id, "payload": {"x": 1}},
            headers=_auth(tokens, "plain"),
        )
        assert closed.status_code == 403
        assert "no flow is configured" in closed.json()["detail"]["error"]

        # Configure the agent.action flow; now ask opens an approval request
        # whose human requester is the agent's owner.
        flow = client.post(
            "/approvals/flows",
            json={"name": "agent actions", "trigger": "agent.action", "approver_role": "org_admin"},
            headers=_auth(tokens, "admin"),
        )
        assert flow.status_code == 200

        machine_token = _agent_token(client, tokens, agent_id)
        opened = client.post(
            "/policy/enforce",
            json={"action": "tool.write", "payload": {"x": 1}},
            headers={"Authorization": f"Bearer {machine_token}"},
        )
        assert opened.status_code == 202, opened.text
        body = opened.json()
        assert body["effect"] == "ask"
        assert body["approval_id"].startswith("appr_")

        approval = client.get(
            "/approvals?box=mine", headers=_auth(tokens, "admin")
        ).json()["requests"]
        assert approval[0]["id"] == body["approval_id"]
        assert approval[0]["requester_type"] == "agent"
        assert approval[0]["requester_agent_id"] == agent_id

        # The owner (the human requester) cannot decide their agent's request.
        self_decided = client.post(
            f"/approvals/{body['approval_id']}/decision",
            json={"approved": True},
            headers=_auth(tokens, "admin"),
        )
        assert self_decided.status_code == 403

        # A different admin approves; the payload survives verbatim.
        peer = client.post(
            f"/approvals/{body['approval_id']}/decision",
            json={"approved": True},
            headers=_auth(tokens, "approver"),
        )
        assert peer.json()["status"] == "approved"
        executed = client.post(
            f"/approvals/{body['approval_id']}/execute",
            headers=_auth(tokens, "admin"),
        )
        assert executed.status_code == 200
        assert executed.json()["payload"]["action"] == "tool.write"
        assert executed.json()["payload"]["payload"] == {"x": 1}

        # The whole trail is searchable by initiator and by agent.
        config_db = Database(config.database_path)
        with config_db.connect() as conn:
            agent_events = _search(conn, agent_id=agent_id)
            assert any(e["action"] == "policy.enforced" for e in agent_events)
            initiated = _search(conn, initiator_type="agent")
            assert any(e["action"] == "approval.request" for e in initiated)


def test_enforce_with_agent_token_cannot_act_for_another_agent(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        agent_a = _activate_agent(client, tokens, "Alpha Bot")
        agent_b = _activate_agent(client, tokens, "Bravo Bot")
        token_a = _agent_token(client, tokens, agent_a)

        probe = client.post(
            "/policy/enforce",
            json={"action": "tool.read", "agent_id": agent_b},
            headers={"Authorization": f"Bearer {token_a}"},
        )
        assert probe.status_code == 403


def _grant(client, tokens, from_agent, to_agent, scope: str) -> str:
    """Grant an OBO credential via the API; returns the one-time plaintext."""

    granted = client.post(
        f"/agents/{from_agent}/delegations",
        json={"to_agent_id": to_agent, "scope": scope},
        headers=_auth(tokens, "admin"),
    )
    assert granted.status_code == 201, granted.text
    return granted.json()["token"]


def test_delegation_intersection_never_widens(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        alpha = _activate_agent(client, tokens, "Alpha Bot")
        bravo = _activate_agent(client, tokens, "Bravo Bot")
        # Alpha may read AND write; Bravo may only read.
        _rule(client, tokens, name="alpha-rw", action="tool.*", effect="allow")
        _rule(client, tokens, name="bravo-read", action="tool.read", effect="allow")
        _rule(client, tokens, name="bravo-write", action="tool.write", effect="block")

        delegation = _grant(client, tokens, alpha, bravo, scope="tool.*")
        bravo_token = _agent_token(client, tokens, bravo)

        # In scope + both sides allow -> allow, chain recorded in response.
        read = client.post(
            "/policy/enforce",
            json={"action": "tool.read", "delegation_token": delegation},
            headers={"Authorization": f"Bearer {bravo_token}"},
        )
        assert read.status_code == 200
        assert read.json()["effect"] == "allow"
        assert read.json()["on_behalf_of"] == alpha

        # In scope, trustee blocked: the intersection never widens (D12).
        write = client.post(
            "/policy/enforce",
            json={"action": "tool.write", "delegation_token": delegation},
            headers={"Authorization": f"Bearer {bravo_token}"},
        )
        assert write.status_code == 403
        assert write.json()["detail"]["rule_name"] == "bravo-write"

        # Out of scope: refused before policies even matter.
        narrow = _grant(client, tokens, alpha, bravo, scope="tool.read")
        out = client.post(
            "/policy/enforce",
            json={"action": "tool.delete", "delegation_token": narrow},
            headers={"Authorization": f"Bearer {bravo_token}"},
        )
        assert out.status_code == 403
        assert "outside the delegated scope" in out.json()["detail"]["error"]

        # The full chain lands in the audit trail and is searchable by agent.
        config_db = Database(config.database_path)
        with config_db.connect() as conn:
            chain_events = _search(conn, agent_id=bravo)
            enforced = next(e for e in chain_events if e["action"] == "policy.enforced")
            assert enforced["detail"]["agent_chain"] == [alpha, bravo]
            assert enforced["detail"]["on_behalf_of"] == alpha
            assert enforced["detail"]["delegation_id"].startswith("dlgt_")


def test_chained_delegation_enforcement_intersects_every_hop(api) -> None:
    """W21: A→B→C — the verdict spans the whole chain; the root is principal.

    Since W22 each hop consults that agent's own scoped rules first (the
    per-agent distinction is live — see test_agent_scoped_rules…); this case
    pins the CHAIN mechanics — per-hop evaluation loop, every-scope
    coverage, the root as principal, the three-element audit chain, the
    depth ceiling, and lazy death on a revoked root.
    """

    config, tokens = api
    with TestClient(create_app(config)) as client:
        alpha = _activate_agent(client, tokens, "Alpha Bot")
        bravo = _activate_agent(client, tokens, "Bravo Bot")
        charlie = _activate_agent(client, tokens, "Charlie Bot")
        _rule(client, tokens, name="chain-read-allow", action="tool.read", effect="allow")
        _rule(client, tokens, name="chain-write-block", action="tool.write", effect="block")

        root = client.post(
            f"/agents/{alpha}/delegations",
            json={"to_agent_id": bravo, "scope": "tool.*"},
            headers=_auth(tokens, "admin"),
        ).json()
        child = client.post(
            f"/agents/{bravo}/delegations",
            json={
                "to_agent_id": charlie,
                "scope": "tool.*",
                "parent_delegation_id": root["id"],
            },
            headers=_auth(tokens, "admin"),
        )
        assert child.status_code == 201, child.text
        child_token = child.json()["token"]
        charlie_credential = _agent_token(client, tokens, charlie)

        # Every scope covers tool.read and the policy allows it: 200, and
        # the ROOT (alpha) is recorded as the principal the chain serves.
        read = client.post(
            "/policy/enforce",
            json={"action": "tool.read", "delegation_token": child_token},
            headers={"Authorization": f"Bearer {charlie_credential}"},
        )
        assert read.status_code == 200
        assert read.json()["on_behalf_of"] == alpha

        # Every hop of the per-hop loop lands on the block for writes.
        write = client.post(
            "/policy/enforce",
            json={"action": "tool.write", "delegation_token": child_token},
            headers={"Authorization": f"Bearer {charlie_credential}"},
        )
        assert write.status_code == 403
        assert write.json()["detail"]["rule_name"] == "chain-write-block"

        # The audit chain carries all three agents, root first.
        config_db = Database(config.database_path)
        with config_db.connect() as conn:
            events = _search(conn, agent_id=charlie)
            enforced = next(e for e in events if e["action"] == "policy.enforced")
            assert enforced["detail"]["agent_chain"] == [alpha, bravo, charlie]
            assert enforced["detail"]["on_behalf_of"] == alpha

        # Revoking the ROOT kills the child lazily (next verify → 401).
        revoked = client.post(
            f"/agents/delegations/{root['id']}/revoke",
            headers=_auth(tokens, "admin"),
        )
        assert revoked.status_code == 200
        dead = client.post(
            "/policy/enforce",
            json={"action": "tool.read", "delegation_token": child_token},
            headers={"Authorization": f"Bearer {charlie_credential}"},
        )
        assert dead.status_code == 401

        # Depth ceiling: child(2) → grandchild(3) is fine, hop 4 is refused.
        root2 = client.post(
            f"/agents/{alpha}/delegations",
            json={"to_agent_id": bravo, "scope": "tool.*"},
            headers=_auth(tokens, "admin"),
        ).json()
        child2 = client.post(
            f"/agents/{bravo}/delegations",
            json={
                "to_agent_id": charlie,
                "scope": "tool.read",
                "parent_delegation_id": root2["id"],
            },
            headers=_auth(tokens, "admin"),
        ).json()
        grandchild = client.post(
            f"/agents/{charlie}/delegations",
            json={
                "to_agent_id": alpha,
                "scope": "tool.read",
                "parent_delegation_id": child2["id"],
            },
            headers=_auth(tokens, "admin"),
        )
        assert grandchild.status_code == 201
        over = client.post(
            f"/agents/{alpha}/delegations",
            json={
                "to_agent_id": bravo,
                "scope": "tool.read",
                "parent_delegation_id": grandchild.json()["id"],
            },
            headers=_auth(tokens, "admin"),
        )
        assert over.status_code == 400
        assert "exceeds depth" in over.json()["detail"]


def test_delegation_enforcement_guardrails(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        alpha = _activate_agent(client, tokens, "Alpha Bot")
        bravo = _activate_agent(client, tokens, "Bravo Bot")
        _rule(client, tokens, name="allow-all", action="tool.*", effect="allow")
        delegation = _grant(client, tokens, alpha, bravo, scope="tool.*")
        alpha_token = _agent_token(client, tokens, alpha)
        bravo_token = _agent_token(client, tokens, bravo)

        # A session cannot drive delegated enforcement (machine channel only).
        via_session = client.post(
            "/policy/enforce",
            json={"action": "tool.read", "agent_id": bravo, "delegation_token": delegation},
            headers=_auth(tokens, "admin"),
        )
        assert via_session.status_code == 400

        # The DELEGATOR presenting the credential is a 403: the delegation
        # names bravo as trustee, not alpha.
        wrong_side = client.post(
            "/policy/enforce",
            json={"action": "tool.read", "delegation_token": delegation},
            headers={"Authorization": f"Bearer {alpha_token}"},
        )
        assert wrong_side.status_code == 403

        # Bogus credential: 401, same as a stale agent token.
        bogus = client.post(
            "/policy/enforce",
            json={"action": "tool.read", "delegation_token": "dlgt_not-real"},
            headers={"Authorization": f"Bearer {bravo_token}"},
        )
        assert bogus.status_code == 401

        # Suspending the delegator kills the delegation on the next request.
        client.post(
            f"/agents/{alpha}/transition",
            json={"to_state": "suspended"},
            headers=_auth(tokens, "admin"),
        )
        stale = client.post(
            "/policy/enforce",
            json={"action": "tool.read", "delegation_token": delegation},
            headers={"Authorization": f"Bearer {bravo_token}"},
        )
        assert stale.status_code == 401
        # Reactivate alpha: reactivation does not resurrect revoked tokens,
        # so a fresh one is issued for the machine-grant path below.
        client.post(
            f"/agents/{alpha}/transition",
            json={"to_state": "active"},
            headers=_auth(tokens, "admin"),
        )
        alpha_token = _agent_token(client, tokens, alpha)

        # Grant guardrails: self-delegation is a 400; a chained re-grant off
        # a missing parent is a 404.
        self_grant = client.post(
            f"/agents/{alpha}/delegations",
            json={"to_agent_id": alpha, "scope": "tool.*"},
            headers=_auth(tokens, "admin"),
        )
        assert self_grant.status_code == 400
        chained = client.post(
            f"/agents/{alpha}/delegations",
            json={
                "to_agent_id": bravo,
                "scope": "tool.*",
                "parent_delegation_id": "dlgt_missing",
            },
            headers=_auth(tokens, "admin"),
        )
        assert chained.status_code == 404

        # Cross-org grant is a 404; a plain member cannot grant (403).
        assert (
            client.post(
                f"/agents/{alpha}/delegations",
                json={"to_agent_id": bravo, "scope": "tool.*"},
                headers=_auth(tokens, "outsider"),
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/agents/{alpha}/delegations",
                json={"to_agent_id": bravo, "scope": "tool.*"},
                headers=_auth(tokens, "plain"),
            ).status_code
            == 403
        )

        # The delegating agent's own token may grant without a session.
        bravo2 = _activate_agent(client, tokens, "Charlie Bot")
        machine_grant = client.post(
            f"/agents/{alpha}/delegations",
            json={"to_agent_id": bravo2, "scope": "tool.read"},
            headers={"Authorization": f"Bearer {alpha_token}"},
        )
        assert machine_grant.status_code == 201
        assert machine_grant.json()["token"].startswith("dlgt_")


def test_delegated_ask_routes_to_approval_with_chain(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        alpha = _activate_agent(client, tokens, "Alpha Bot")
        bravo = _activate_agent(client, tokens, "Bravo Bot")
        # ask ∩ ask -> ask; ask ∩ allow -> ask (strictest wins).
        _rule(client, tokens, name="alpha-ask", action="tool.write", effect="ask")
        _rule(client, tokens, name="bravo-ask", action="tool.write", effect="ask")
        client.post(
            "/approvals/flows",
            json={"name": "agent actions", "trigger": "agent.action", "approver_role": "org_admin"},
            headers=_auth(tokens, "admin"),
        )
        delegation = _grant(client, tokens, alpha, bravo, scope="tool.write")
        bravo_token = _agent_token(client, tokens, bravo)

        opened = client.post(
            "/policy/enforce",
            json={
                "action": "tool.write",
                "payload": {"n": 1},
                "delegation_token": delegation,
            },
            headers={"Authorization": f"Bearer {bravo_token}"},
        )
        assert opened.status_code == 202, opened.text
        body = opened.json()
        assert body["effect"] == "ask"

        # The accountable requester is the TRUSTEE's owner (admin, who owns
        # every fixture agent); the payload carries the OBO trail.
        approval = client.get(
            "/approvals?box=mine", headers=_auth(tokens, "admin")
        ).json()["requests"][0]
        assert approval["id"] == body["approval_id"]
        assert approval["requester_agent_id"] == bravo
        assert approval["payload"]["on_behalf_of"] == alpha
        assert approval["payload"]["delegation_id"].startswith("dlgt_")

        # The peer approves; execution returns the original payload.
        client.post(
            f"/approvals/{body['approval_id']}/decision",
            json={"approved": True},
            headers=_auth(tokens, "approver"),
        )
        executed = client.post(
            f"/approvals/{body['approval_id']}/execute",
            headers=_auth(tokens, "admin"),
        )
        assert executed.status_code == 200
        assert executed.json()["payload"]["payload"] == {"n": 1}

        # Revoke endpoint: idempotent 404 on the second call, and the
        # delegation list shows both directions for either agent.
        listing = client.get(
            f"/agents/{alpha}/delegations", headers=_auth(tokens, "admin")
        ).json()["delegations"]
        assert listing and listing[0]["from_agent_id"] == alpha
        revoked = client.post(
            f"/agents/delegations/{listing[0]['id']}/revoke",
            headers=_auth(tokens, "admin"),
        )
        assert revoked.status_code == 200
        assert (
            client.post(
                f"/agents/delegations/{listing[0]['id']}/revoke",
                headers=_auth(tokens, "admin"),
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"/agents/{alpha}/delegations", headers=_auth(tokens, "plain")
            ).status_code
            == 403
        )


def test_agent_scoped_rules_api_override_and_fallback(api) -> None:
    """W22: agent-scoped rules via the API — creation, cross-org 404, and
    the two-scope override on plain single-agent enforcement."""

    config, tokens = api
    with TestClient(create_app(config)) as client:
        alpha = _activate_agent(client, tokens, "Alpha Bot")
        bravo = _activate_agent(client, tokens, "Bravo Bot")
        _rule(client, tokens, name="org-wide-allow", action="tool.*", effect="allow")

        scoped = client.post(
            "/policy/rules",
            json={
                "name": "alpha-exec-block",
                "action": "tool.exec",
                "effect": "block",
                "agent_id": alpha,
            },
            headers=_auth(tokens, "admin"),
        )
        assert scoped.status_code == 201, scoped.text
        assert scoped.json()["agent_id"] == alpha

        listed = client.get("/policy/rules", headers=_auth(tokens, "admin")).json()
        assert {r["name"]: r["agent_id"] for r in listed["rules"]} == {
            "org-wide-allow": None,
            "alpha-exec-block": alpha,
        }

        # A foreign-org agent cannot be bound (the outsider admin acts in Beta).
        cross = client.post(
            "/policy/rules",
            json={
                "name": "cross-org-scoped",
                "action": "tool.exec",
                "effect": "block",
                "agent_id": alpha,
            },
            headers=_auth(tokens, "outsider"),
        )
        assert cross.status_code == 404

        alpha_token = _agent_token(client, tokens, alpha)
        bravo_token = _agent_token(client, tokens, bravo)

        # Scoped block overrides the org-level allow for THAT agent.
        blocked = client.post(
            "/policy/enforce",
            json={"action": "tool.exec"},
            headers={"Authorization": f"Bearer {alpha_token}"},
        )
        assert blocked.status_code == 403
        assert blocked.json()["detail"]["rule_name"] == "alpha-exec-block"

        # Another agent still rides the org level.
        allowed = client.post(
            "/policy/enforce",
            json={"action": "tool.exec"},
            headers={"Authorization": f"Bearer {bravo_token}"},
        )
        assert allowed.status_code == 200

        # No scoped match on this action → fallback to the org level.
        fallback = client.post(
            "/policy/enforce",
            json={"action": "tool.read"},
            headers={"Authorization": f"Bearer {alpha_token}"},
        )
        assert fallback.status_code == 200
        assert fallback.json()["rule_name"] == "org-wide-allow"


def test_chain_middle_hop_agent_scoped_block_wins(api) -> None:
    """W22 × W21: a scoped rule on the MIDDLE hop of a chain tightens the
    chain's intersection — the per-agent distinction the W21 loop waited for."""

    config, tokens = api
    with TestClient(create_app(config)) as client:
        alpha = _activate_agent(client, tokens, "Alpha Bot")
        bravo = _activate_agent(client, tokens, "Bravo Bot")
        charlie = _activate_agent(client, tokens, "Charlie Bot")
        _rule(client, tokens, name="org-read-allow", action="tool.read", effect="allow")

        root = client.post(
            f"/agents/{alpha}/delegations",
            json={"to_agent_id": bravo, "scope": "tool.*"},
            headers=_auth(tokens, "admin"),
        ).json()
        child = client.post(
            f"/agents/{bravo}/delegations",
            json={
                "to_agent_id": charlie,
                "scope": "tool.read",
                "parent_delegation_id": root["id"],
            },
            headers=_auth(tokens, "admin"),
        )
        assert child.status_code == 201, child.text
        child_token = child.json()["token"]
        charlie_credential = _agent_token(client, tokens, charlie)

        # Before any scoped rule: every hop allows → 200.
        open_verdict = client.post(
            "/policy/enforce",
            json={"action": "tool.read", "delegation_token": child_token},
            headers={"Authorization": f"Bearer {charlie_credential}"},
        )
        assert open_verdict.status_code == 200

        # A scoped block on the MIDDLE agent (bravo) — not the trustee, not
        # the root — tightens the intersection to a refusal.
        scoped = client.post(
            "/policy/rules",
            json={
                "name": "bravo-read-block",
                "action": "tool.read",
                "effect": "block",
                "agent_id": bravo,
            },
            headers=_auth(tokens, "admin"),
        )
        assert scoped.status_code == 201
        tightened = client.post(
            "/policy/enforce",
            json={"action": "tool.read", "delegation_token": child_token},
            headers={"Authorization": f"Bearer {charlie_credential}"},
        )
        assert tightened.status_code == 403
        assert tightened.json()["detail"]["rule_name"] == "bravo-read-block"

        # Removing the scoped rule reopens the chain (fallback to org level).
        removed = client.delete(
            f"/policy/rules/{scoped.json()['id']}", headers=_auth(tokens, "admin")
        )
        assert removed.status_code in (200, 204)
        reopened = client.post(
            "/policy/enforce",
            json={"action": "tool.read", "delegation_token": child_token},
            headers={"Authorization": f"Bearer {charlie_credential}"},
        )
        assert reopened.status_code == 200
