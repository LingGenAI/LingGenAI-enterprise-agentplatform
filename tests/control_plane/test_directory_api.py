"""Directory administration API: permissions, org boundary, provisioning (R7.2)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.profiles import HermesProfileAdapter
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
        root = create_user(conn, acme, "root", user_id="user-root")
        outsider = create_user(conn, beta, "outsider", user_id="user-outsider")
        assign_role(conn, admin, "builtin:org_admin")
        assign_role(conn, root, "builtin:platform_admin")
        tokens = {}
        for name, user_id in (
            ("admin", admin), ("plain", plain), ("root", root), ("outsider", outsider)
        ):
            tokens[name] = issue_session(conn, user_id, idp="local", ttl_seconds=3600).token
    return config, database, tokens


def _auth(tokens, name):
    return {"Authorization": f"Bearer {tokens[name]}"}


def test_org_management_is_platform_admin_only(api) -> None:
    config, _db, tokens = api
    with TestClient(create_app(config)) as client:
        assert client.get("/orgs", headers=_auth(tokens, "plain")).status_code == 403
        assert client.post(
            "/orgs", json={"name": "Gamma"}, headers=_auth(tokens, "admin")
        ).status_code == 403
        created = client.post("/orgs", json={"name": "Gamma"}, headers=_auth(tokens, "root"))
        assert created.status_code == 201

        admin_orgs = client.get("/orgs", headers=_auth(tokens, "admin")).json()["organizations"]
        assert [org["id"] for org in admin_orgs] == ["org-acme"]
        root_orgs = client.get("/orgs", headers=_auth(tokens, "root")).json()["organizations"]
        assert {"Acme", "Beta", "Gamma"} <= {org["name"] for org in root_orgs}


def test_user_provisioning_freeze_and_cross_org_guard(api) -> None:
    config, database, tokens = api
    with TestClient(create_app(config)) as client:
        created = client.post(
            "/users",
            json={"username": "alice", "password": "s3cret-pass-2026"},
            headers=_auth(tokens, "admin"),
        )
        assert created.status_code == 201
        user_id = created.json()["id"]
        assert HermesProfileAdapter().exists(user_id)

        with database.connect() as conn:
            stored = conn.execute(
                "SELECT password_hash, status FROM users WHERE id = ?", (user_id,)
            ).fetchone()
            assert "s3cret-pass-2026" not in stored[0]

        # Cross-org freeze is refused as not-found, not executed.
        cross = client.post(
            "/users/user-outsider/status",
            json={"status": "disabled"},
            headers=_auth(tokens, "admin"),
        )
        assert cross.status_code == 404
        with database.connect() as conn:
            assert conn.execute(
                "SELECT status FROM users WHERE id = 'user-outsider'"
            ).fetchone()[0] == "active"

        assert client.post(
            f"/users/{user_id}/status", json={"status": "disabled"}, headers=_auth(tokens, "admin")
        ).json() == {"status": "disabled"}
        assert client.post(
            f"/users/{user_id}/status", json={"status": "active"}, headers=_auth(tokens, "admin")
        ).json() == {"status": "active"}

        users = client.get("/users", headers=_auth(tokens, "admin")).json()["users"]
        assert {user["username"] for user in users} >= {"admin", "plain", "root", "alice"}
        assert client.get("/users", headers=_auth(tokens, "plain")).status_code == 403


def test_roles_and_quota_policy_management(api) -> None:
    config, database, tokens = api
    with TestClient(create_app(config)) as client:
        role = client.post(
            "/roles",
            json={"name": "support", "permissions": ["agent.use", "approvals.handle"]},
            headers=_auth(tokens, "admin"),
        )
        assert role.status_code == 201

        assigned = client.post(
            "/users/user-plain/roles",
            json={"role": "support", "action": "assign"},
            headers=_auth(tokens, "admin"),
        )
        assert assigned.status_code == 200

        roles = client.get("/roles", headers=_auth(tokens, "admin")).json()["roles"]
        support = next(item for item in roles if item["name"] == "support")
        assert support["permissions"] == ["agent.use", "approvals.handle"]
        assert not support["builtin"]
        assert client.get("/roles", headers=_auth(tokens, "plain")).status_code == 403

        policy = client.post(
            "/quota/policies",
            json={"scope": "org", "scope_id": "org-acme", "period": "day", "token_limit": 5000},
            headers=_auth(tokens, "admin"),
        )
        assert policy.status_code == 200
        other_org = client.post(
            "/quota/policies",
            json={"scope": "org", "scope_id": "org-beta", "period": "day", "token_limit": 1},
            headers=_auth(tokens, "admin"),
        )
        assert other_org.status_code == 403

        policies = client.get("/quota/policies", headers=_auth(tokens, "admin")).json()["policies"]
        assert any(p["scope_id"] == "org-acme" and p["token_limit"] == 5000 for p in policies)
        with database.connect() as conn:
            assert conn.execute(
                "SELECT token_limit FROM quota_policies WHERE scope = 'org' AND scope_id = 'org-acme'"
            ).fetchone()[0] == 5000
