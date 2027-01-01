"""Agent registry + context-candidate API (Track A A0 / Track W W2)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session


@pytest.fixture
def hermes_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / ".hermes"
    root.mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(root))
    return root


@pytest.fixture
def api(tmp_path: Path, hermes_root: Path):
    config = ControlPlaneConfig(database_path=tmp_path / "cp.db")
    database = Database(config.database_path)
    database.initialize()
    with database.connect() as conn, conn:
        acme = create_organization(conn, "Acme", org_id="org-acme")
        beta = create_organization(conn, "Beta", org_id="org-beta")
        admin = create_user(conn, acme, "admin", user_id="user-admin")
        plain = create_user(conn, acme, "plain", user_id="user-plain")
        approver = create_user(conn, acme, "approver", user_id="user-approver")
        outsider = create_user(conn, beta, "outsider", user_id="user-outsider")
        assign_role(conn, admin, "builtin:org_admin")
        assign_role(conn, approver, "builtin:org_admin")
        assign_role(conn, outsider, "builtin:org_admin")
        tokens = {
            "admin": issue_session(conn, admin, idp="local", ttl_seconds=3600).token,
            "plain": issue_session(conn, plain, idp="local", ttl_seconds=3600).token,
            "approver": issue_session(conn, approver, idp="local", ttl_seconds=3600).token,
            "outsider": issue_session(conn, outsider, idp="local", ttl_seconds=3600).token,
        }
    return config, tokens


def _auth(tokens, name: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens[name]}"}


def _create_agent(client: TestClient, tokens, **overrides):
    body = {"name": "Ops Bot", "cost_center": "ENG-42", "blueprint": {"model": "gpt-x"}}
    body.update(overrides)
    return client.post("/agents", json=body, headers=_auth(tokens, "admin"))


def test_roster_visibility_org_isolation_and_duplicates(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        created = _create_agent(client, tokens)
        assert created.status_code == 201
        agent = created.json()
        assert agent["lifecycle_state"] == "draft"
        assert agent["owner_id"] == "user-admin"
        assert agent["owner_username"] == "admin"
        assert agent["risk_tier"] == "medium"
        assert agent["blueprint"] == {"model": "gpt-x"}

        # Any org member can read the roster and one agent.
        listed = client.get("/agents", headers=_auth(tokens, "plain"))
        assert listed.status_code == 200
        assert [row["id"] for row in listed.json()["agents"]] == [agent["id"]]
        assert client.get(f"/agents/{agent['id']}", headers=_auth(tokens, "plain")).status_code == 200
        assert client.get("/agents?state=draft", headers=_auth(tokens, "plain")).json()["agents"]
        assert client.get("/agents?state=bogus", headers=_auth(tokens, "plain")).status_code == 400
        assert client.get("/agents?q=ops", headers=_auth(tokens, "plain")).json()["agents"]

        # Duplicate names are rejected per org.
        assert _create_agent(client, tokens, name="Ops Bot").status_code == 409

        # Another org sees nothing and cannot read or transition by id (404).
        outsider_list = client.get("/agents", headers=_auth(tokens, "outsider")).json()
        assert outsider_list["agents"] == []
        assert client.get(f"/agents/{agent['id']}", headers=_auth(tokens, "outsider")).status_code == 404
        assert (
            client.post(
                f"/agents/{agent['id']}/transition",
                json={"to_state": "registered"},
                headers=_auth(tokens, "outsider"),
            ).status_code
            == 404
        )
        assert client.get(f"/agents/{agent['id']}/events", headers=_auth(tokens, "outsider")).status_code == 404
        assert client.get("/agents", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_lifecycle_state_machine_and_separation_of_duties(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        agent = _create_agent(client, tokens).json()
        agent_id = agent["id"]

        # Illegal jump draft -> active.
        assert (
            client.post(
                f"/agents/{agent_id}/transition",
                json={"to_state": "active"},
                headers=_auth(tokens, "approver"),
            ).status_code
            == 409
        )
        # draft -> registered by approver.
        registered = client.post(
            f"/agents/{agent_id}/transition",
            json={"to_state": "registered", "reason": "submitted for review"},
            headers=_auth(tokens, "approver"),
        )
        assert registered.status_code == 200
        assert registered.json()["lifecycle_state"] == "registered"

        # The owner cannot approve their own agent even with agents.approve.
        self_approve = client.post(
            f"/agents/{agent_id}/transition",
            json={"to_state": "approved"},
            headers=_auth(tokens, "admin"),
        )
        assert self_approve.status_code == 403
        assert "self-approval" in self_approve.json()["detail"]

        # A different approver approves, then the rest of the lifecycle runs.
        assert (
            client.post(
                f"/agents/{agent_id}/transition",
                json={"to_state": "approved"},
                headers=_auth(tokens, "approver"),
            ).json()["lifecycle_state"]
            == "approved"
        )
        for state in ("active", "suspended", "active", "retired"):
            response = client.post(
                f"/agents/{agent_id}/transition",
                json={"to_state": state},
                headers=_auth(tokens, "approver"),
            )
            assert response.status_code == 200, state
            assert response.json()["lifecycle_state"] == state
        # Retired is terminal.
        assert (
            client.post(
                f"/agents/{agent_id}/transition",
                json={"to_state": "active"},
                headers=_auth(tokens, "approver"),
            ).status_code
            == 409
        )
        assert (
            client.post(
                f"/agents/{agent_id}/transition",
                json={"to_state": "nonsense"},
                headers=_auth(tokens, "approver"),
            ).status_code
            == 400
        )

        events = client.get(f"/agents/{agent_id}/events", headers=_auth(tokens, "plain")).json()["events"]
        states = [event["to_state"] for event in events]
        assert states == ["retired", "active", "suspended", "active", "approved", "registered", "draft"]
        assert events[0]["from_state"] == "active"
        assert events[0]["actor_id"] == "user-approver"


def test_agent_write_permissions_and_patch(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        # Plain users cannot register or patch agents.
        assert (
            client.post("/agents", json={"name": "Nope"}, headers=_auth(tokens, "plain")).status_code
            == 403
        )
        agent = _create_agent(client, tokens).json()
        assert (
            client.patch(
                f"/agents/{agent['id']}",
                json={"version": "9.9.9"},
                headers=_auth(tokens, "plain"),
            ).status_code
            == 403
        )

        patched = client.patch(
            f"/agents/{agent['id']}",
            json={"version": "1.2.0", "cost_center": "OPS-7", "risk_tier": "high"},
            headers=_auth(tokens, "admin"),
        )
        assert patched.status_code == 200
        assert patched.json()["version"] == "1.2.0"
        assert patched.json()["cost_center"] == "OPS-7"
        assert patched.json()["risk_tier"] == "high"

        assert (
            client.patch(
                f"/agents/{agent['id']}",
                json={"risk_tier": "extreme"},
                headers=_auth(tokens, "admin"),
            ).status_code
            == 400
        )
        assert (
            client.patch(
                f"/agents/{agent['id']}",
                json={"owner_id": "user-outsider"},
                headers=_auth(tokens, "admin"),
            ).status_code
            == 400
        )
        _create_agent(client, tokens, name="Second Bot")
        assert (
            client.patch(
                f"/agents/{agent['id']}",
                json={"name": "Second Bot"},
                headers=_auth(tokens, "admin"),
            ).status_code
            == 409
        )


def test_context_candidates_queue_review_and_sod(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        submitted = client.post(
            "/context/candidates",
            json={"title": "Deploy window", "content": "Cutovers happen on Tuesdays", "scope": "team"},
            headers=_auth(tokens, "plain"),
        )
        assert submitted.status_code == 201
        candidate = submitted.json()
        assert candidate["status"] == "pending"
        assert candidate["author_id"] == "user-plain"

        # The author sees their own submissions; inbox needs context.review.
        mine = client.get("/context/candidates?box=mine", headers=_auth(tokens, "plain"))
        assert [c["id"] for c in mine.json()["candidates"]] == [candidate["id"]]
        assert (
            client.get("/context/candidates?box=inbox", headers=_auth(tokens, "plain")).status_code
            == 403
        )
        assert (
            client.post(
                f"/context/candidates/{candidate['id']}/decision",
                json={"approved": True},
                headers=_auth(tokens, "plain"),
            ).status_code
            == 403
        )

        inbox = client.get("/context/candidates?box=inbox", headers=_auth(tokens, "admin"))
        assert inbox.status_code == 200
        assert [c["id"] for c in inbox.json()["candidates"]] == [candidate["id"]]

        decided = client.post(
            f"/context/candidates/{candidate['id']}/decision",
            json={"approved": True},
            headers=_auth(tokens, "admin"),
        )
        assert decided.status_code == 200
        assert decided.json()["status"] == "approved"
        assert decided.json()["reviewer_id"] == "user-admin"
        # Deciding twice conflicts.
        assert (
            client.post(
                f"/context/candidates/{candidate['id']}/decision",
                json={"approved": False},
                headers=_auth(tokens, "admin"),
            ).status_code
            == 409
        )
        # Approved candidates leave the pending inbox filter.
        pending = client.get("/context/candidates?box=inbox&status=pending", headers=_auth(tokens, "admin"))
        assert pending.json()["candidates"] == []

        # Self-review is refused even with context.review.
        own = client.post(
            "/context/candidates",
            json={"title": "Own idea", "content": "Should be reviewed by someone else"},
            headers=_auth(tokens, "admin"),
        ).json()
        self_review = client.post(
            f"/context/candidates/{own['id']}/decision",
            json={"approved": True},
            headers=_auth(tokens, "admin"),
        )
        assert self_review.status_code == 403
        assert "self-review" in self_review.json()["detail"]

        # Validation and org isolation.
        assert (
            client.post(
                "/context/candidates",
                json={"title": "Bad", "content": "x", "kind": "gossip"},
                headers=_auth(tokens, "plain"),
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/context/candidates/{candidate['id']}/decision",
                json={"approved": False},
                headers=_auth(tokens, "outsider"),
            ).status_code
            == 404
        )
        assert (
            client.get("/context/candidates?box=inbox", headers=_auth(tokens, "outsider")).json()[
                "candidates"
            ]
            == []
        )


def test_me_reports_effective_permissions(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        admin_me = client.get("/auth/me", headers=_auth(tokens, "admin")).json()
        assert {"agents.manage", "agents.approve", "context.review"} <= set(admin_me["permissions"])
        # The plain user holds no role in this fixture, hence no permissions.
        plain_me = client.get("/auth/me", headers=_auth(tokens, "plain")).json()
        assert plain_me["permissions"] == []
