"""Authorization matrix for every admin surface (R7.3).

Each endpoint is exercised with an under-privileged principal and with the role
that should pass. The matrix is the contract the console's navigation mirrors.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.rbac import assign_role, create_organization, create_role, create_user
from control_plane.sessions import issue_session

# (method, path, permission that unlocks it, requires platform_admin)
ADMIN_SURFACES = [
    ("GET", "/orgs", "users.manage", False),
    ("POST", "/orgs", "platform_admin", True),
    ("GET", "/users", "users.manage", False),
    ("GET", "/roles", "roles.manage", False),
    ("POST", "/roles", "roles.manage", False),
    ("GET", "/quota/policies", "quota.manage", False),
    ("POST", "/quota/policies", "quota.manage", False),
    ("GET", "/usage/report", "quota.manage", False),
    ("GET", "/audit/search", "audit.view", False),
    ("GET", "/audit/integrity", "audit.view", False),
    ("GET", "/credentials", "credentials.manage", False),
    ("GET", "/models", "models.manage", False),
    ("POST", "/models", "models.manage", False),
    ("GET", "/approvals?box=inbox", "approvals.handle", False),
    ("POST", "/agents", "agents.manage", False),
    ("GET", "/context/candidates?box=inbox", "context.review", False),
    ("POST", "/agents/agent-missing/tokens", "agents.manage", False),
    ("POST", "/policy/rules", "policy.manage", False),
    ("PUT", "/managed-settings", "policy.manage", False),
]

_BODIES = {
    ("POST", "/orgs"): {"name": "X"},
    ("POST", "/roles"): {"name": "x", "permissions": ["agent.use"]},
    ("POST", "/quota/policies"): {"scope": "user", "scope_id": "nobody", "period": "day"},
    ("POST", "/agents"): {"name": "X"},
    ("POST", "/agents/agent-missing/tokens"): {},
    ("POST", "/policy/rules"): {"name": "x", "action": "tool.*", "effect": "allow"},
    ("PUT", "/managed-settings"): {"agent_token_max_ttl": 600},
    ("POST", "/models"): {
        "name": "perm-model",
        "provider": "deepseek",
        "upstream_url": "https://llm.example.com/v1/chat/completions",
    },
}


@pytest.fixture
def api(tmp_path: Path):
    config = ControlPlaneConfig(database_path=tmp_path / "cp.db")
    database = Database(config.database_path)
    database.initialize()
    with database.connect() as conn, conn:
        org = create_organization(conn, "Acme", org_id="org-acme")
        users = {
            name: create_user(conn, org, name, user_id=f"user-{name}")
            for name in ("plain", "auditor", "limited", "admin")
        }
        assign_role(conn, users["auditor"], "builtin:auditor")
        assign_role(conn, users["admin"], "builtin:org_admin")
        quota_only = create_role(
            conn, "quota-only", org_id=org, permissions={"quota.manage"}
        )
        assign_role(conn, users["limited"], quota_only)
        tokens = {
            name: issue_session(conn, user_id, idp="local", ttl_seconds=3600).token
            for name, user_id in users.items()
        }
    return config, tokens


def _call(client: TestClient, method: str, path: str, token: str):
    headers = {"Authorization": f"Bearer {token}"}
    return client.request(method, path, headers=headers, json=_BODIES.get((method, path)))


def test_plain_user_is_denied_every_admin_surface(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        for method, path, _permission, _platform in ADMIN_SURFACES:
            response = _call(client, method, path, tokens["plain"])
            assert response.status_code == 403, f"{method} {path} should deny plain user, got {response.status_code}"


def test_auditor_only_reaches_audit(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        for method, path, permission, _platform in ADMIN_SURFACES:
            response = _call(client, method, path, tokens["auditor"])
            if permission == "audit.view":
                assert response.status_code == 200, f"{path} should allow auditor"
            else:
                assert response.status_code == 403, f"{method} {path} should deny auditor"


def test_custom_role_grants_exactly_its_permissions(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        for method, path, permission, platform in ADMIN_SURFACES:
            response = _call(client, method, path, tokens["limited"])
            if permission == "quota.manage":
                # POST /quota/policies with a nonexistent user is a domain 400,
                # which still proves the authorization gate was passed.
                assert response.status_code in (200, 400), f"{method} {path} should pass quota-only role"
            else:
                assert response.status_code == 403, f"{method} {path} should deny quota-only role"


def test_org_admin_passes_but_not_platform_only(api) -> None:
    config, tokens = api
    with TestClient(create_app(config)) as client:
        for method, path, _permission, platform in ADMIN_SURFACES:
            response = _call(client, method, path, tokens["admin"])
            if platform:
                assert response.status_code == 403, f"{method} {path} must stay platform-admin only"
            else:
                # 404 marks a path-parameter surface (agent-missing) whose
                # authorization gate was passed; the domain simply found nothing.
                assert response.status_code in (200, 201, 400, 404), f"{method} {path} should allow org_admin"


def test_unauthenticated_is_401(api) -> None:
    config, _tokens = api
    with TestClient(create_app(config)) as client:
        for method, path, _permission, _platform in ADMIN_SURFACES:
            response = client.request(method, path, json=_BODIES.get((method, path)))
            assert response.status_code == 401, f"{method} {path} should require a session"
