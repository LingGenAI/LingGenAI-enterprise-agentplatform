"""B8 resource-level RBAC: per-resource access and manage grants on top of module permissions."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.credentials import CredentialCipher, PoolEmptyError, acquire_credential
from control_plane.rbac import assign_role, create_organization, create_team, create_user
from control_plane.sessions import issue_session
from control_plane.tokens import create_token

ORG_ID = "org-acme"
UPSTREAM_CHAT = "https://llm.example.com/v1/chat/completions"


class FakeRetrieveUpstream:
    """Fake context upstream so retrieval can be exercised without the network."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, url: str, payload: dict, headers: dict) -> dict:
        self.calls += 1
        return {"hits": [{"text": "授权后可见的检索结果", "score": 1.0, "source": "grant.md"}]}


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


def _seed(database: Database) -> dict:
    """Org Acme: admin (org_admin), alice/carol (user), bob (user in line-a under plant), auditor."""

    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme", org_id=ORG_ID)
        plant = create_team(conn, org_id, "plant")
        line_a = create_team(conn, org_id, "line-a", parent_id=plant)
        admin = create_user(conn, org_id, "admin1")
        alice = create_user(conn, org_id, "alice")
        bob = create_user(conn, org_id, "bob", team_id=line_a)
        carol = create_user(conn, org_id, "carol")
        auditor = create_user(conn, org_id, "auditor")
        assign_role(conn, admin, "builtin:org_admin")
        assign_role(conn, alice, "builtin:user")
        assign_role(conn, bob, "builtin:user")
        assign_role(conn, carol, "builtin:user")
        assign_role(conn, auditor, "builtin:auditor")
        conn.execute(
            """
            INSERT INTO context_sources (id, org_id, name, kind, endpoint_url, visible_roles)
            VALUES ('src_restricted', ?, '管理员手册', 'http', 'https://kb.example/admin', 'builtin:org_admin'),
                   ('src_open', ?, '公共文档', 'http', 'https://kb.example/open', '')
            """,
            (org_id, org_id),
        )
        conn.execute(
            """
            INSERT INTO models (id, org_id, name, display_name, provider, upstream_url, upstream_model)
            VALUES ('model_pub', ?, 'public-model', 'public-model', 'dashscope', ?, 'public-model'),
                   ('model_restricted', ?, 'qwen-plus', 'qwen-plus', 'dashscope', ?, 'qwen-plus')
            """,
            (org_id, UPSTREAM_CHAT, org_id, UPSTREAM_CHAT),
        )
        conn.execute(
            "INSERT INTO model_roles (model_id, role_id) VALUES ('model_restricted', 'builtin:org_admin')"
        )
        sessions = {
            "admin": issue_session(conn, admin, idp="local", ttl_seconds=3600).token,
            "alice": issue_session(conn, alice, idp="local", ttl_seconds=3600).token,
            "bob": issue_session(conn, bob, idp="local", ttl_seconds=3600).token,
            "carol": issue_session(conn, carol, idp="local", ttl_seconds=3600).token,
            "auditor": issue_session(conn, auditor, idp="local", ttl_seconds=3600).token,
        }
        pats = {
            name: create_token(conn, user_id=user_id, org_id=org_id, name="cli").token
            for name, user_id in (("alice", alice), ("bob", bob), ("carol", carol))
        }
    return {
        "org_id": org_id,
        "plant": plant,
        "line_a": line_a,
        "alice": alice,
        "bob": bob,
        "carol": carol,
        "sessions": sessions,
        "pats": pats,
    }


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _grant(client: TestClient, admin: str, **body):
    return client.post("/resource-grants", json=body, headers=_auth(admin))


def _revoke(client: TestClient, admin: str, **body):
    return client.post("/resource-grants/revoke", json=body, headers=_auth(admin))


def test_access_grants_extend_visibility_for_models_sources_mcp_and_credentials(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    admin = _auth(seeded["sessions"]["admin"])
    upstream = FakeRetrieveUpstream()
    application = create_app(config, context_transport=upstream)

    with TestClient(application) as client:
        # --- grant administration requires the module permission -----------------
        assert (
            _grant(client, seeded["sessions"]["alice"], resource_type="model", resource_id="model_restricted",
                   principal_type="user", principal_id=seeded["alice"], level="access").status_code
            == 403
        )
        assert (
            _grant(client, seeded["sessions"]["auditor"], resource_type="context_source", resource_id="src_restricted",
                   principal_type="user", principal_id=seeded["alice"]).status_code
            == 403
        )
        assert client.get("/resource-grants?resource_type=model&resource_id=model_restricted").status_code == 401
        # validation
        assert (
            _grant(client, seeded["sessions"]["admin"], resource_type="bogus", resource_id="x",
                   principal_type="user", principal_id=seeded["alice"]).status_code
            == 400
        )
        assert (
            _grant(client, seeded["sessions"]["admin"], resource_type="model", resource_id="model_missing",
                   principal_type="user", principal_id=seeded["alice"]).status_code
            == 404
        )
        assert (
            _grant(client, seeded["sessions"]["admin"], resource_type="model", resource_id="model_restricted",
                   principal_type="user", principal_id="user_missing").status_code
            == 404
        )
        assert (
            _grant(client, seeded["sessions"]["admin"], resource_type="model", resource_id="model_restricted",
                   principal_type="robot", principal_id=seeded["alice"]).status_code
            == 400
        )
        assert (
            _grant(client, seeded["sessions"]["admin"], resource_type="model", resource_id="model_restricted",
                   principal_type="user", principal_id=seeded["alice"], level="owner").status_code
            == 400
        )
        assert (
            _grant(client, seeded["sessions"]["admin"], resource_type="preset", resource_id="preset_x",
                   principal_type="user", principal_id=seeded["alice"], level="access").status_code
            == 400
        )
        # --- model access grant ---------------------------------------------------
        alice_v1 = {item["id"] for item in client.get("/v1/models", headers=_auth(seeded["pats"]["alice"])).json()["data"]}
        assert alice_v1 == {"public-model"}

        created = _grant(
            client,
            seeded["sessions"]["admin"],
            resource_type="model",
            resource_id="model_restricted",
            principal_type="user",
            principal_id=seeded["alice"],
            level="access",
        )
        assert created.status_code == 201
        grant = created.json()["grant"]
        assert created.json()["grant_id"].startswith("rg_")
        assert grant["principal_type"] == "user"
        assert grant["principal_label"] == "alice"
        assert grant["level"] == "access"

        alice_v2 = client.get("/v1/models", headers=_auth(seeded["pats"]["alice"]))
        assert alice_v2.status_code == 200
        assert {item["id"] for item in alice_v2.json()["data"]} == {"public-model", "qwen-plus"}
        # other users unaffected; a manage grant replaces the level (upsert)
        assert {i["id"] for i in client.get("/v1/models", headers=_auth(seeded["pats"]["carol"])).json()["data"]} == {"public-model"}
        upserted = _grant(
            client,
            seeded["sessions"]["admin"],
            resource_type="model",
            resource_id="model_restricted",
            principal_type="user",
            principal_id=seeded["alice"],
            level="manage",
        )
        assert upserted.status_code == 201
        assert upserted.json()["grant_id"] == created.json()["grant_id"]
        assert upserted.json()["grant"]["level"] == "manage"

        listing = client.get("/resource-grants?resource_type=model&resource_id=model_restricted", headers=admin)
        assert listing.status_code == 200
        assert [g["principal_label"] for g in listing.json()["grants"]] == ["alice"]
        assert listing.json()["grants"][0]["level"] == "manage"

        # revoke → visibility falls back to role visibility
        revoked = _revoke(
            client,
            seeded["sessions"]["admin"],
            resource_type="model",
            resource_id="model_restricted",
            principal_type="user",
            principal_id=seeded["alice"],
        )
        assert revoked.status_code == 200 and revoked.json()["revoked"] is True
        assert (
            _revoke(
                client,
                seeded["sessions"]["admin"],
                resource_type="model",
                resource_id="model_restricted",
                principal_type="user",
                principal_id=seeded["alice"],
            ).status_code
            == 404
        )
        assert {i["id"] for i in client.get("/v1/models", headers=_auth(seeded["pats"]["alice"])).json()["data"]} == {"public-model"}

        # --- team grant inherits down the team chain (bob in line-a ← plant) ------
        team_grant = _grant(
            client,
            seeded["sessions"]["admin"],
            resource_type="model",
            resource_id="model_restricted",
            principal_type="team",
            principal_id=seeded["plant"],
            level="access",
        )
        assert team_grant.status_code == 201
        assert team_grant.json()["grant"]["principal_label"] == "plant"
        assert {i["id"] for i in client.get("/v1/models", headers=_auth(seeded["pats"]["bob"])).json()["data"]} == {"public-model", "qwen-plus"}
        assert {i["id"] for i in client.get("/v1/models", headers=_auth(seeded["pats"]["carol"])).json()["data"]} == {"public-model"}

        # --- context source access grant (list + retrieval) ------------------------
        alice_sources = client.get("/context/sources", headers=_auth(seeded["pats"]["alice"]))
        assert [item["id"] for item in alice_sources.json()["sources"]] == ["src_open"]
        assert (
            client.post(
                "/context/sources/src_restricted/retrieve",
                json={"query": "首件检验"},
                headers=_auth(seeded["pats"]["alice"]),
            ).status_code
            == 404
        )
        assert (
            _grant(
                client,
                seeded["sessions"]["admin"],
                resource_type="context_source",
                resource_id="src_restricted",
                principal_type="user",
                principal_id=seeded["alice"],
            ).status_code
            == 201
        )
        listed = client.get("/context/sources", headers=_auth(seeded["pats"]["alice"]))
        assert [item["id"] for item in listed.json()["sources"]] == ["src_open", "src_restricted"]
        retrieved = client.post(
            "/context/sources/src_restricted/retrieve",
            json={"query": "首件检验"},
            headers=_auth(seeded["pats"]["alice"]),
        )
        assert retrieved.status_code == 200
        assert retrieved.json()["hits"] == [
            {"text": "授权后可见的检索结果", "score": 1.0, "source": "grant.md"}
        ]
        assert upstream.calls == 1

        # --- MCP server access grant (catalog + proxy gate) ------------------------
        server = client.post(
            "/mcp-servers",
            json={
                "name": "ops-tools",
                "transport": "http",
                "endpoint": "https://mcp.example/rpc",
                "visible_roles": ["org_admin"],
            },
            headers=admin,
        )
        assert server.status_code == 201
        server_id = server.json()["server_id"]
        tools_before = client.get("/context/tools", headers=_auth(seeded["pats"]["alice"]))
        assert tools_before.status_code == 200
        assert server_id not in {item["id"] for item in tools_before.json()["tools"]}
        assert client.get(f"/context/mcp/{server_id}/tools", headers=_auth(seeded["pats"]["alice"])).status_code == 404
        assert (
            _grant(
                client,
                seeded["sessions"]["admin"],
                resource_type="mcp_server",
                resource_id=server_id,
                principal_type="user",
                principal_id=seeded["alice"],
            ).status_code
            == 201
        )
        tools_after = client.get("/context/tools", headers=_auth(seeded["pats"]["alice"]))
        assert server_id in {item["id"] for item in tools_after.json()["tools"]}
        # visibility now passes, so the proxy gate answers 409 (proxy_mode off) rather than 404
        assert client.get(f"/context/mcp/{server_id}/tools", headers=_auth(seeded["pats"]["alice"])).status_code == 409

        # --- credential grants: any grant turns an org credential whitelist-only ---
        primary = client.post(
            "/credentials",
            json={"provider": "dashscope", "label": "primary", "secret": "sk-primary"},
            headers=admin,
        )
        assert primary.status_code == 200
        primary_id = primary.json()["credential_id"]
        reserved = client.post(
            "/credentials",
            json={"provider": "dashscope", "label": "reserved", "secret": "sk-reserved"},
            headers=admin,
        )
        assert reserved.status_code == 200
        reserved_id = reserved.json()["credential_id"]

        cipher = CredentialCipher.from_config(config.credential_encryption_key)

        def _acquire(user_id: str | None):
            with database.connect() as conn, conn:
                return acquire_credential(
                    conn, cipher, org_id=ORG_ID, provider="dashscope", user_id=user_id
                )

        # zero grants → shared org pool (either credential may be checked out)
        assert _acquire(seeded["carol"]).secret in {"sk-primary", "sk-reserved"}
        # restrict `reserved` to alice; disable `primary` → bob/carol hit an empty pool
        assert (
            _grant(
                client,
                seeded["sessions"]["admin"],
                resource_type="credential",
                resource_id=reserved_id,
                principal_type="user",
                principal_id=seeded["alice"],
            ).status_code
            == 201
        )
        assert (
            client.post(f"/credentials/{primary_id}/status", json={"status": "disabled"}, headers=admin).status_code
            == 200
        )
        assert _acquire(seeded["alice"]).secret == "sk-reserved"
        with pytest.raises(PoolEmptyError):
            _acquire(seeded["bob"])
        with pytest.raises(PoolEmptyError):
            _acquire(None)
        # a team grant on the credential lets the team chain (bob) check it out
        assert (
            _grant(
                client,
                seeded["sessions"]["admin"],
                resource_type="credential",
                resource_id=reserved_id,
                principal_type="team",
                principal_id=seeded["plant"],
            ).status_code
            == 201
        )
        assert _acquire(seeded["bob"]).secret == "sk-reserved"
        # re-enabling the unrestricted credential restores the shared pool for everyone else:
        # `reserved` stays whitelist-only (alice + plant), so carol only gets the unrestricted key
        assert (
            client.post(f"/credentials/{primary_id}/status", json={"status": "active"}, headers=admin).status_code
            == 200
        )
        assert _acquire(seeded["carol"]).secret == "sk-primary"
        assert _acquire(seeded["alice"]).secret in {"sk-primary", "sk-reserved"}

    with database.connect() as conn:
        actions = {
            row[0]
            for row in conn.execute(
                "SELECT action FROM audit_events WHERE action LIKE 'resource_grant.%'"
            ).fetchall()
        }
    assert actions == {"resource_grant.create", "resource_grant.revoke"}


def test_manage_grants_delegate_single_resource_administration(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    admin = _auth(seeded["sessions"]["admin"])
    alice_session = seeded["sessions"]["alice"]

    with TestClient(create_app(config)) as client:
        # resources owned by admin
        preset_a = client.post("/presets", json={"name": "analyst"}, headers=admin).json()["preset_id"]
        preset_b = client.post("/presets", json={"name": "reviewer"}, headers=admin).json()["preset_id"]
        source_a = client.post(
            "/context-sources",
            json={"name": "工序文档", "kind": "http", "endpoint_url": "https://kb.example/a"},
            headers=admin,
        ).json()["source_id"]
        source_b = client.post(
            "/context-sources",
            json={"name": "设备手册", "kind": "http", "endpoint_url": "https://kb.example/b"},
            headers=admin,
        ).json()["source_id"]
        server_a = client.post(
            "/mcp-servers",
            json={"name": "mcp-a", "transport": "http", "endpoint": "https://mcp.example/a"},
            headers=admin,
        ).json()["server_id"]
        server_b = client.post(
            "/mcp-servers",
            json={"name": "mcp-b", "transport": "http", "endpoint": "https://mcp.example/b"},
            headers=admin,
        ).json()["server_id"]
        model_a = client.post(
            "/models",
            json={"name": "model-a", "provider": "dashscope", "upstream_url": UPSTREAM_CHAT},
            headers=admin,
        ).json()["model_id"]
        model_b = client.post(
            "/models",
            json={"name": "model-b", "provider": "dashscope", "upstream_url": UPSTREAM_CHAT},
            headers=admin,
        ).json()["model_id"]
        credential_a = client.post(
            "/credentials",
            json={"provider": "dashscope", "label": "a", "secret": "sk-a"},
            headers=admin,
        ).json()["credential_id"]
        credential_b = client.post(
            "/credentials",
            json={"provider": "dashscope", "label": "b", "secret": "sk-b"},
            headers=admin,
        ).json()["credential_id"]
        admin_token = seeded["sessions"]["admin"]
        skills = {}
        for name in ("sop-a", "sop-b"):
            uploaded = client.post(
                "/skills",
                content=_skill_archive(name),
                headers={**_auth(admin_token), "Content-Type": "application/zip"},
            )
            assert uploaded.status_code == 201, uploaded.text
            skills[name] = uploaded.json()["skill_id"]

        # --- without grants: module permission is required everywhere --------------
        assert client.post(f"/presets/{preset_a}", json={"description": "x"}, headers=_auth(alice_session)).status_code == 403
        assert client.post(f"/context-sources/{source_a}", json={"description": "x"}, headers=_auth(alice_session)).status_code == 403
        assert client.post(f"/mcp-servers/{server_a}", json={"description": "x"}, headers=_auth(alice_session)).status_code == 403
        assert client.post(f"/models/{model_a}/status", json={"status": "disabled"}, headers=_auth(alice_session)).status_code == 403
        assert client.post(f"/credentials/{credential_a}/status", json={"status": "disabled"}, headers=_auth(alice_session)).status_code == 403
        assert client.post(f"/skills/{skills['sop-a']}/status", json={"status": "disabled"}, headers=_auth(alice_session)).status_code == 403

        # --- admin delegates manage on one resource of each type to alice ----------
        delegations = [
            ("preset", preset_a),
            ("skill", skills["sop-a"]),
            ("context_source", source_a),
            ("mcp_server", server_a),
            ("model", model_a),
            ("credential", credential_a),
        ]
        for resource_type, resource_id in delegations:
            granted = _grant(
                client,
                seeded["sessions"]["admin"],
                resource_type=resource_type,
                resource_id=resource_id,
                principal_type="user",
                principal_id=seeded["alice"],
                level="manage",
            )
            assert granted.status_code == 201, (resource_type, granted.text)

        # preset: update + status on the delegated preset, 403 on a sibling
        patched = client.post(f"/presets/{preset_a}", json={"description": "委托修改"}, headers=_auth(alice_session))
        assert patched.status_code == 200 and patched.json()["updated"] is True
        assert (
            client.post(f"/presets/{preset_a}/status", json={"status": "disabled"}, headers=_auth(alice_session)).status_code
            == 200
        )
        assert (
            client.post(f"/presets/{preset_a}/status", json={"status": "active"}, headers=_auth(alice_session)).status_code
            == 200
        )
        assert client.post(f"/presets/{preset_b}", json={"description": "x"}, headers=_auth(alice_session)).status_code == 403
        assert client.get("/presets", headers=_auth(alice_session)).status_code == 403  # listing stays module-level
        # a delegated manager cannot re-delegate
        assert (
            _grant(
                client,
                alice_session,
                resource_type="preset",
                resource_id=preset_a,
                principal_type="user",
                principal_id=seeded["bob"],
                level="manage",
            ).status_code
            == 403
        )
        # the delegated edit is persisted
        listed = client.get("/presets", headers=admin).json()["presets"]
        assert next(item for item in listed if item["id"] == preset_a)["description"] == "委托修改"

        # skill: status on the delegated skill, 403 on its sibling
        assert (
            client.post(f"/skills/{skills['sop-a']}/status", json={"status": "disabled"}, headers=_auth(alice_session)).status_code
            == 200
        )
        assert (
            client.post(f"/skills/{skills['sop-b']}/status", json={"status": "disabled"}, headers=_auth(alice_session)).status_code
            == 403
        )

        # context source + MCP server
        assert (
            client.post(f"/context-sources/{source_a}", json={"description": "委托"}, headers=_auth(alice_session)).status_code
            == 200
        )
        assert (
            client.post(f"/context-sources/{source_a}/status", json={"status": "disabled"}, headers=_auth(alice_session)).status_code
            == 200
        )
        assert client.post(f"/context-sources/{source_b}/status", json={"status": "disabled"}, headers=_auth(alice_session)).status_code == 403
        assert (
            client.post(f"/mcp-servers/{server_a}", json={"description": "委托"}, headers=_auth(alice_session)).status_code
            == 200
        )
        assert (
            client.post(f"/mcp-servers/{server_a}/status", json={"status": "disabled"}, headers=_auth(alice_session)).status_code
            == 200
        )
        assert client.post(f"/mcp-servers/{server_b}/status", json={"status": "disabled"}, headers=_auth(alice_session)).status_code == 403

        # model + credential
        assert (
            client.post(f"/models/{model_a}/status", json={"status": "disabled"}, headers=_auth(alice_session)).status_code
            == 200
        )
        assert (
            client.post(f"/models/{model_a}", json={"display_name": "委托改名"}, headers=_auth(alice_session)).status_code
            == 200
        )
        assert client.post(f"/models/{model_b}/status", json={"status": "disabled"}, headers=_auth(alice_session)).status_code == 403
        assert (
            client.post(f"/credentials/{credential_a}/status", json={"status": "disabled"}, headers=_auth(alice_session)).status_code
            == 200
        )
        assert client.post(f"/credentials/{credential_b}/status", json={"status": "disabled"}, headers=_auth(alice_session)).status_code == 403

        # --- a manage grant implies access ----------------------------------------
        assert (
            _grant(
                client,
                seeded["sessions"]["admin"],
                resource_type="context_source",
                resource_id="src_restricted",
                principal_type="user",
                principal_id=seeded["carol"],
                level="manage",
            ).status_code
            == 201
        )
        carol_sources = client.get("/context/sources", headers=_auth(seeded["pats"]["carol"])).json()["sources"]
        assert "src_restricted" in {item["id"] for item in carol_sources}

        # --- team manage grant inherits down the chain (bob in line-a ← plant) ----
        assert (
            _grant(
                client,
                seeded["sessions"]["admin"],
                resource_type="preset",
                resource_id=preset_b,
                principal_type="team",
                principal_id=seeded["line_a"],
                level="manage",
            ).status_code
            == 201
        )
        assert (
            client.post(f"/presets/{preset_b}", json={"description": "团队委托"}, headers=_auth(seeded["sessions"]["bob"])).status_code
            == 200
        )
        assert (
            client.post(f"/presets/{preset_b}", json={"description": "x"}, headers=_auth(seeded["sessions"]["carol"])).status_code
            == 403
        )

        # --- auditor has no manage rights anywhere ---------------------------------
        assert (
            client.post(f"/presets/{preset_a}", json={"description": "x"}, headers=_auth(seeded["sessions"]["auditor"])).status_code
            == 403
        )
