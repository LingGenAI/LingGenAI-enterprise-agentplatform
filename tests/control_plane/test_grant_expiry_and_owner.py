"""V1.2 C3: grant expiry (expires_at) and resource ownership (created_by)."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane import resource_grants as grants_store
from control_plane.credentials import (
    CredentialCipher,
    PoolEmptyError,
    acquire_credential,
    add_credential,
)
from control_plane.rbac import (
    assign_role,
    create_organization,
    create_role,
    create_team,
    create_user,
)
from control_plane.sessions import issue_session
from control_plane.tokens import create_token

ORG_ID = "org-acme"
UPSTREAM_CHAT = "https://llm.example.com/v1/chat/completions"
FUTURE = "2099-01-01T08:00:00+08:00"
FUTURE_UTC = "2099-01-01T00:00:00Z"


def _skill_archive(name: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            f"{name}/SKILL.md",
            f"---\nname: {name}\ndescription: 技能 {name}\nversion: 1.0.0\n---\n\n正文。\n",
        )
    return buffer.getvalue()


@pytest.fixture
def config(tmp_path: Path) -> ControlPlaneConfig:
    return ControlPlaneConfig(
        database_path=tmp_path / "control-plane.db",
        credential_encryption_key=Fernet.generate_key().decode("ascii"),
    )


@pytest.fixture
def database(config: ControlPlaneConfig) -> Database:
    store = Database(config.database_path)
    store.initialize()
    return store


def _seed(database: Database, config: ControlPlaneConfig) -> dict:
    cipher = CredentialCipher.from_config(config.credential_encryption_key)
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme", org_id=ORG_ID)
        plant = create_team(conn, org_id, "plant")
        admin = create_user(conn, org_id, "admin1")
        alice = create_user(conn, org_id, "alice")
        bob = create_user(conn, org_id, "bob", team_id=plant)
        delegate = create_user(conn, org_id, "delegate")
        delegate_role = create_role(
            conn,
            "context-creator",
            org_id=org_id,
            permissions=frozenset({"context.manage"}),
        )
        assign_role(conn, admin, "builtin:org_admin")
        assign_role(conn, alice, "builtin:user")
        assign_role(conn, bob, "builtin:user")
        assign_role(conn, delegate, delegate_role)
        conn.execute(
            """
            INSERT INTO context_sources (id, org_id, name, kind, endpoint_url, visible_roles)
            VALUES ('src_restricted', ?, '管理员手册', 'http', 'https://kb.example/admin', 'builtin:org_admin')
            """,
            (org_id,),
        )
        conn.execute(
            """
            INSERT INTO models (id, org_id, name, display_name, provider, upstream_url, upstream_model)
            VALUES ('model_restricted', ?, 'qwen-plus', 'qwen-plus', 'dashscope', ?, 'qwen-plus')
            """,
            (org_id, UPSTREAM_CHAT),
        )
        conn.execute(
            "INSERT INTO model_roles (model_id, role_id) VALUES ('model_restricted', 'builtin:org_admin')"
        )
        credential_id = add_credential(
            conn, cipher, org_id=org_id, provider="dashscope", label="org-key", secret="sk-org-0001"
        )
        sessions = {
            name: issue_session(conn, user_id, idp="local", ttl_seconds=3600).token
            for name, user_id in (
                ("admin", admin),
                ("alice", alice),
                ("bob", bob),
                ("delegate", delegate),
            )
        }
        pats = {
            name: create_token(conn, user_id=user_id, org_id=org_id, name="cli").token
            for name, user_id in (("alice", alice), ("bob", bob))
        }
    return {
        "admin": admin,
        "alice": alice,
        "bob": bob,
        "delegate": delegate,
        "delegate_role": delegate_role,
        "plant": plant,
        "credential_id": credential_id,
        "sessions": sessions,
        "pats": pats,
    }


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_grant_expiry_validation_normalization_and_upsert(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    admin = _auth(seeded["sessions"]["admin"])

    with TestClient(create_app(config)) as client:
        base = {
            "resource_type": "context_source",
            "resource_id": "src_restricted",
            "principal_type": "user",
            "principal_id": seeded["alice"],
        }
        # invalid expiry values answer 400
        past = client.post(
            "/resource-grants", json={**base, "level": "access", "expires_at": "2020-01-01T00:00:00Z"},
            headers=admin,
        )
        assert past.status_code == 400 and "must be in the future" in past.json()["detail"]
        naive = client.post(
            "/resource-grants", json={**base, "level": "access", "expires_at": "2099-01-01T00:00:00"},
            headers=admin,
        )
        assert naive.status_code == 400 and "timezone offset" in naive.json()["detail"]
        garbage = client.post(
            "/resource-grants", json={**base, "level": "access", "expires_at": "tomorrow"}, headers=admin
        )
        assert garbage.status_code == 400 and "ISO-8601" in garbage.json()["detail"]

        # an offset timestamp is normalised to UTC and echoed in the response
        created = client.post(
            "/resource-grants", json={**base, "level": "access", "expires_at": FUTURE}, headers=admin
        )
        assert created.status_code == 201, created.text
        grant = created.json()["grant"]
        assert grant["expires_at"] == FUTURE_UTC
        assert grant["expired"] is False

        listed = client.get(
            f"/resource-grants?resource_type=context_source&resource_id=src_restricted", headers=admin
        ).json()["grants"]
        assert listed[0]["expires_at"] == FUTURE_UTC
        assert listed[0]["expired"] is False

        # re-granting without expires_at clears the expiry (same grant row)
        cleared = client.post("/resource-grants", json={**base, "level": "access"}, headers=admin)
        assert cleared.status_code == 201
        assert cleared.json()["grant"]["expires_at"] is None
        assert cleared.json()["grant_id"] == grant["id"]
        assert (
            client.get(
                "/resource-grants?resource_type=context_source&resource_id=src_restricted", headers=admin
            ).json()["grants"][0]["expires_at"]
            is None
        )

    with database.connect() as conn:
        details = [
            json.loads(row[0])
            for row in conn.execute(
                "SELECT detail_json FROM audit_events WHERE action = 'resource_grant.create' ORDER BY rowid"
            ).fetchall()
        ]
        assert details[-2]["expires_at"] == FUTURE_UTC
        assert details[-1]["expires_at"] is None


def test_expired_grants_stop_matching_and_stay_listed(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    admin = _auth(seeded["sessions"]["admin"])
    cipher = CredentialCipher.from_config(config.credential_encryption_key)

    with TestClient(create_app(config)) as client:
        # alice (role visible only to org_admin resources) gets an expiring access grant
        for resource_type, resource_id in (
            ("context_source", "src_restricted"),
            ("model", "model_restricted"),
            ("credential", seeded["credential_id"]),
        ):
            response = client.post(
                "/resource-grants",
                json={
                    "resource_type": resource_type,
                    "resource_id": resource_id,
                    "principal_type": "user",
                    "principal_id": seeded["alice"],
                    "level": "access",
                    "expires_at": FUTURE,
                },
                headers=admin,
            )
            assert response.status_code == 201, response.text

        # while the grant is live alice sees the restricted model on the gateway
        models = client.get("/v1/models", headers=_auth(seeded["pats"]["alice"]))
        assert [entry["id"] for entry in models.json()["data"]] == ["qwen-plus"]
        hidden = client.get("/v1/models", headers=_auth(seeded["pats"]["bob"]))
        assert hidden.json()["data"] == []

        with database.connect() as conn:
            conn.execute(
                "UPDATE resource_grants SET expires_at = '2000-01-01T00:00:00Z' WHERE org_id = ?",
                (ORG_ID,),
            )
            conn.commit()

        # after expiry: gateway no longer lists the model, grants stay listed as expired
        assert client.get("/v1/models", headers=_auth(seeded["pats"]["alice"])).json()["data"] == []
        listed = client.get(
            "/resource-grants?resource_type=model&resource_id=model_restricted", headers=admin
        ).json()["grants"]
        assert len(listed) == 1
        assert listed[0]["expired"] is True

        with database.connect() as conn:
            assert not grants_store.has_grant(
                conn,
                org_id=ORG_ID,
                resource_type="context_source",
                resource_id="src_restricted",
                user_id=seeded["alice"],
            )
            assert (
                grants_store.granted_resource_ids(
                    conn, org_id=ORG_ID, resource_type="model", user_id=seeded["alice"]
                )
                == set()
            )
            assert not grants_store.can_access(
                conn,
                org_id=ORG_ID,
                resource_type="context_source",
                resource_id="src_restricted",
                user_id=seeded["alice"],
                role_ids=set(),
                visible_roles=("builtin:org_admin",),
            )
            # the credential's only grant expired → it drops out of whitelist mode
            assert (
                grants_store.restricted_resource_ids(conn, org_id=ORG_ID, resource_type="credential")
                == set()
            )
            assert acquire_credential(
                conn, cipher, org_id=ORG_ID, provider="dashscope", user_id=seeded["bob"]
            ).secret == "sk-org-0001"
            assert acquire_credential(
                conn, cipher, org_id=ORG_ID, provider="dashscope", user_id=seeded["alice"]
            ).secret == "sk-org-0001"

        # a live grant keeps the whitelist closed to non-granted users
        assert (
            client.post(
                "/resource-grants",
                json={
                    "resource_type": "credential",
                    "resource_id": seeded["credential_id"],
                    "principal_type": "user",
                    "principal_id": seeded["alice"],
                    "level": "access",
                    "expires_at": FUTURE,
                },
                headers=admin,
            ).status_code
            == 201
        )
        with database.connect() as conn, conn:
            assert grants_store.restricted_resource_ids(
                conn, org_id=ORG_ID, resource_type="credential"
            ) == {seeded["credential_id"]}
            assert acquire_credential(
                conn, cipher, org_id=ORG_ID, provider="dashscope", user_id=seeded["alice"]
            ).secret == "sk-org-0001"
            with pytest.raises(PoolEmptyError):
                acquire_credential(conn, cipher, org_id=ORG_ID, provider="dashscope", user_id=seeded["bob"])
        # a team grant applies to every team member while unexpired
        assert (
            client.post(
                "/resource-grants",
                json={
                    "resource_type": "credential",
                    "resource_id": seeded["credential_id"],
                    "principal_type": "team",
                    "principal_id": seeded["plant"],
                    "level": "access",
                },
                headers=admin,
            ).status_code
            == 201
        )
        with database.connect() as conn:
            assert acquire_credential(
                conn, cipher, org_id=ORG_ID, provider="dashscope", user_id=seeded["bob"]
            ).secret == "sk-org-0001"
        assert cipher  # cipher constructed once above


def test_resource_owner_can_manage_what_they_created(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    admin = _auth(seeded["sessions"]["admin"])
    delegate = _auth(seeded["sessions"]["delegate"])

    with TestClient(create_app(config)) as client:
        created = client.post(
            "/context-sources", json={"name": "团队知识库", "kind": "builtin"}, headers=delegate
        )
        assert created.status_code == 201, created.text
        source_id = created.json()["source_id"]

        # the creator of every resource type is recorded in created_by
        model = client.post(
            "/models",
            json={
                "name": "owned-chat",
                "provider": "dashscope",
                "upstream_url": UPSTREAM_CHAT,
            },
            headers=admin,
        )
        assert model.status_code == 200
        mcp = client.post(
            "/mcp-servers",
            json={"name": "owned-mcp", "transport": "http", "endpoint": "https://mcp.example/tools"},
            headers=admin,
        )
        assert mcp.status_code == 201, mcp.text
        preset = client.post(
            "/presets", json={"name": "owned-preset", "context_sources": [source_id]}, headers=admin
        )
        assert preset.status_code == 201, preset.text
        skill = client.post(
            "/skills",
            content=_skill_archive("owned-skill"),
            headers={**admin, "Content-Type": "application/zip"},
        )
        assert skill.status_code == 201, skill.text
        credential = client.post(
            "/credentials",
            json={"provider": "dashscope", "label": "owned-key", "secret": "sk-owned-0001"},
            headers=admin,
        )
        assert credential.status_code == 200, credential.text

        # drop the delegate's module permission: the owner still administers its own source
        with database.connect() as conn, conn:
            conn.execute(
                "DELETE FROM role_permissions WHERE role_id = ? AND permission_code = 'context.manage'",
                (seeded["delegate_role"],),
            )
            owners = {
                "context_sources": conn.execute(
                    "SELECT created_by FROM context_sources WHERE id = ?", (source_id,)
                ).fetchone()[0],
                "models": conn.execute(
                    "SELECT created_by FROM models WHERE id = ?", (model.json()["model_id"],)
                ).fetchone()[0],
                "mcp_servers": conn.execute(
                    "SELECT created_by FROM mcp_servers WHERE id = ?", (mcp.json()["server_id"],)
                ).fetchone()[0],
                "agent_presets": conn.execute(
                    "SELECT created_by FROM agent_presets WHERE id = ?", (preset.json()["preset_id"],)
                ).fetchone()[0],
                "skill_packages": conn.execute(
                    "SELECT created_by FROM skill_packages WHERE id = ?", (skill.json()["skill_id"],)
                ).fetchone()[0],
                "credentials": conn.execute(
                    "SELECT created_by FROM credentials WHERE id = ?",
                    (credential.json()["credential_id"],),
                ).fetchone()[0],
            }
        assert owners["context_sources"] == seeded["delegate"]
        assert set(owners.values()) == {seeded["delegate"], seeded["admin"]}
        assert owners["models"] == owners["mcp_servers"] == owners["agent_presets"] == seeded["admin"]
        assert owners["skill_packages"] == owners["credentials"] == seeded["admin"]

        # creating new sources now needs the permission again …
        assert (
            client.post(
                "/context-sources", json={"name": "另一个知识库", "kind": "builtin"}, headers=delegate
            ).status_code
            == 403
        )
        # … but the owner may still administer the source it created
        renamed = client.post(
            f"/context-sources/{source_id}", json={"name": "团队知识库 v2"}, headers=delegate
        )
        assert renamed.status_code == 200, renamed.text
        # manage passed: the request reaches the handler (400 = no embedding model, not 403)
        reindex = client.post(f"/context-sources/{source_id}/reindex", headers=delegate)
        assert reindex.status_code == 400
        # a different non-admin user still cannot manage it
        assert (
            client.post(
                f"/context-sources/{source_id}",
                json={"name": "非所有者改名"},
                headers=_auth(seeded["sessions"]["bob"]),
            ).status_code
            == 403
        )
        # administrators holding the module permission are unaffected
        assert (
            client.post(
                f"/context-sources/{source_id}", json={"name": "团队知识库"}, headers=admin
            ).status_code
            == 200
        )

    with database.connect() as conn:
        assert grants_store.is_owner(
            conn,
            org_id=ORG_ID,
            resource_type="context_source",
            resource_id=source_id,
            user_id=seeded["delegate"],
        )
        assert not grants_store.is_owner(
            conn,
            org_id=ORG_ID,
            resource_type="context_source",
            resource_id=source_id,
            user_id=seeded["bob"],
        )
        # ownership also passes the visibility check for restricted resources
        assert grants_store.can_access(
            conn,
            org_id=ORG_ID,
            resource_type="context_source",
            resource_id=source_id,
            user_id=seeded["delegate"],
            role_ids=set(),
            visible_roles=("builtin:org_admin",),
        )
        assert not grants_store.can_access(
            conn,
            org_id=ORG_ID,
            resource_type="context_source",
            resource_id=source_id,
            user_id=seeded["bob"],
            role_ids=set(),
            visible_roles=("builtin:org_admin",),
        )
