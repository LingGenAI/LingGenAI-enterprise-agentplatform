"""Tenant runtime isolation: policy precedence, rollout and cross-tenant guards."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session
from control_plane.tenant_runtime import (
    RuntimePolicyError,
    apply_to_profile,
    effective_policy,
    profile_config_fragment,
    upsert_policy,
)
from hermes_cli.config import read_user_config_raw


@pytest.fixture
def hermes_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / ".hermes"
    root.mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(root))
    return root


@pytest.fixture
def config(tmp_path: Path) -> ControlPlaneConfig:
    return ControlPlaneConfig(database_path=tmp_path / "cp.db")


@pytest.fixture
def database(config: ControlPlaneConfig) -> Database:
    store = Database(config.database_path)
    store.initialize()
    return store


@pytest.fixture
def seeded(database: Database) -> dict:
    with database.connect() as conn, conn:
        acme = create_organization(conn, "Acme", org_id="org-acme")
        beta = create_organization(conn, "Beta", org_id="org-beta")
        admin = create_user(conn, acme, "admin", user_id="user-admin")
        plain = create_user(conn, acme, "plain", user_id="user-plain")
        tenant = create_user(
            conn, acme, "tenant", user_id="user-tenant", profile_id="user-tenant"
        )
        other = create_user(
            conn, beta, "other", user_id="user-other", profile_id="user-other"
        )
        assign_role(conn, admin, "builtin:org_admin")
        tokens = {
            name: issue_session(conn, uid, idp="local", ttl_seconds=3600).token
            for name, uid in (
                ("admin", admin),
                ("plain", plain),
                ("tenant", tenant),
                ("other", other),
            )
        }
    return {"tokens": tokens}


def _auth(seeded: dict, name: str) -> dict:
    return {"Authorization": f"Bearer {seeded['tokens'][name]}"}


def _put_policy(client: TestClient, seeded: dict, **overrides):
    payload = {
        "scope": "user",
        "scope_id": "user-tenant",
        "backend": "docker",
        "network_mode": "egress",
        "cpu": 2,
        "memory_mb": 4096,
        "disk_mb": 20480,
        **overrides,
    }
    return client.put("/runtime/policies", json=payload, headers=_auth(seeded, "admin"))


def test_policy_requires_admin_and_valid_sandbox_values(
    config: ControlPlaneConfig, seeded: dict, hermes_root: Path
) -> None:
    with TestClient(create_app(config)) as client:
        denied = client.put(
            "/runtime/policies",
            json={"scope": "user", "scope_id": "user-tenant"},
            headers=_auth(seeded, "plain"),
        )
        assert denied.status_code == 403

        # A non-sandboxed backend would break tenant isolation and is refused.
        assert _put_policy(client, seeded, backend="local").status_code == 400
        assert _put_policy(client, seeded, network_mode="host").status_code == 400
        assert _put_policy(client, seeded, memory_mb=0).status_code == 400
        assert _put_policy(client, seeded, cpu=-1).status_code == 400
        assert _put_policy(client, seeded, memory_mb=64).status_code == 400


def test_org_default_and_user_override_precedence(database: Database, seeded: dict) -> None:
    with database.connect() as conn, conn:
        upsert_policy(
            conn, scope="org", scope_id="org-acme", actor_id="user-admin",
            network_mode="airgap", memory_mb=1024,
        )
        policy = effective_policy(conn, "user-tenant")
        assert policy is not None
        assert policy.network_mode == "airgap"
        assert policy.memory_mb == 1024

        upsert_policy(
            conn, scope="user", scope_id="user-tenant", actor_id="user-admin",
            network_mode="egress", cpu=4, memory_mb=8192,
        )
        override = effective_policy(conn, "user-tenant")
        assert override is not None
        assert override.network_mode == "egress"
        assert override.cpu == 4
        assert override.memory_mb == 8192

        # A tenant in another org with no declared policy stays unmanaged.
        assert effective_policy(conn, "user-other") is None


def test_cross_tenant_policy_writes_are_refused(
    config: ControlPlaneConfig, seeded: dict, hermes_root: Path
) -> None:
    with TestClient(create_app(config)) as client:
        other_org = _put_policy(client, seeded, scope="org", scope_id="org-beta")
        assert other_org.status_code == 403
        other_user = _put_policy(client, seeded, scope_id="user-other")
        assert other_user.status_code == 404
        missing = _put_policy(client, seeded, scope_id="user-nobody")
        assert missing.status_code == 404


def test_user_policy_rolls_out_to_the_tenants_own_profile_config(
    config: ControlPlaneConfig, database: Database, seeded: dict, hermes_root: Path
) -> None:
    from control_plane.profiles import HermesProfileAdapter

    HermesProfileAdapter.create("user-tenant")
    with TestClient(create_app(config)) as client:
        response = _put_policy(client, seeded)
        assert response.status_code == 200, response.text
        applied = response.json()["applied"]
        assert applied["fragment"]["terminal"]["backend"] == "docker"
        assert applied["fragment"]["terminal"]["docker_shared_container_key"] == ""

        config_path = HermesProfileAdapter.path("user-tenant") / "config.yaml"
        written = read_user_config_raw(config_path)
        assert written["terminal"]["backend"] == "docker"
        assert written["terminal"]["container_cpu"] == 2
        assert written["terminal"]["container_memory"] == 4096
        assert written["terminal"]["docker_network"] is True
        assert written["terminal"]["docker_shared_container_key"] == ""
        assert written["proxy"] == {"enabled": True, "enforce_on_docker": True}

        # Reapplying an air-gap posture keeps other settings and drops networking.
        airgap = _put_policy(client, seeded, network_mode="airgap", cpu=1)
        assert airgap.status_code == 200
        rewritten = read_user_config_raw(config_path)
        assert rewritten["terminal"]["docker_network"] is False
        assert rewritten["terminal"]["container_memory"] == 4096


def test_rollout_preserves_unrelated_profile_settings(
    database: Database, seeded: dict, hermes_root: Path
) -> None:
    from control_plane.profiles import HermesProfileAdapter
    from hermes_cli.config import atomic_config_write

    HermesProfileAdapter.create("user-tenant")
    config_path = HermesProfileAdapter.path("user-tenant") / "config.yaml"
    atomic_config_write(config_path, {"model": {"default": "custom-model"}, "terminal": {"timeout": 120}})

    with database.connect() as conn, conn:
        upsert_policy(
            conn, scope="user", scope_id="user-tenant", actor_id="user-admin", memory_mb=2048
        )
        apply_to_profile(conn, "user-tenant")

    merged = read_user_config_raw(config_path)
    assert merged["model"] == {"default": "custom-model"}
    assert merged["terminal"]["timeout"] == 120
    assert merged["terminal"]["backend"] == "docker"


def test_runtime_me_reports_isolation_without_leaking_other_tenants(
    config: ControlPlaneConfig, database: Database, seeded: dict, hermes_root: Path
) -> None:
    with database.connect() as conn, conn:
        upsert_policy(conn, scope="org", scope_id="org-acme", actor_id="user-admin")
    with TestClient(create_app(config)) as client:
        mine = client.get("/runtime/me", headers=_auth(seeded, "tenant"))
        assert mine.status_code == 200
        report = mine.json()
        assert report["enforced"] is True
        assert report["container_scope"] == "per-profile"
        assert report["shared_containers_allowed"] is False
        assert report["profile_id"] == "user-tenant"
        assert report["policy"]["backend"] == "docker"

        unmanaged = client.get("/runtime/me", headers=_auth(seeded, "other")).json()
        assert unmanaged["enforced"] is False
        assert unmanaged["container_scope"] == "unmanaged"


def test_two_tenants_never_share_a_container_identity(
    database: Database, seeded: dict, hermes_root: Path
) -> None:
    """The cross-tenant acceptance contract: distinct profiles, no shared key."""

    with database.connect() as conn, conn:
        for user_id in ("user-tenant", "user-other"):
            upsert_policy(conn, scope="user", scope_id=user_id, actor_id="user-admin")

    with database.connect() as conn:
        profiles = dict(
            conn.execute(
                "SELECT id, profile_id FROM users WHERE id IN ('user-tenant', 'user-other')"
            ).fetchall()
        )
    assert profiles["user-tenant"] != profiles["user-other"]
    for user_id in profiles:
        fragment = profile_config_fragment(_policy_for(database, user_id))
        assert fragment["terminal"]["docker_shared_container_key"] == ""
        assert fragment["terminal"]["backend"] == "docker"


def _policy_for(database: Database, user_id: str):
    with database.connect() as conn:
        policy = effective_policy(conn, user_id)
    assert policy is not None
    return policy


def test_apply_route_requires_a_declared_policy(
    config: ControlPlaneConfig, database: Database, seeded: dict, hermes_root: Path
) -> None:
    from control_plane.profiles import HermesProfileAdapter

    HermesProfileAdapter.create("user-tenant")
    with TestClient(create_app(config)) as client:
        missing = client.post(
            "/runtime/policies/apply",
            json={"user_id": "user-tenant"},
            headers=_auth(seeded, "admin"),
        )
        assert missing.status_code == 404

        with database.connect() as conn, conn:
            upsert_policy(conn, scope="org", scope_id="org-acme", actor_id="user-admin")
        applied = client.post(
            "/runtime/policies/apply",
            json={"user_id": "user-tenant"},
            headers=_auth(seeded, "admin"),
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["applied"]["fragment"]["terminal"]["backend"] == "docker"

        with pytest.raises(RuntimePolicyError):
            with database.connect() as conn:
                effective_policy(conn, "user-nobody")
