"""V1.2 C4: client bootstrap bundle GET /me/bootstrap."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session
from control_plane.tokens import create_token

ORG_ID = "org-acme"
OTHER_ORG_ID = "org-other"
CHAT_UPSTREAM = "https://llm.example.com/v1/chat/completions"
EMBED_UPSTREAM = "https://emb.example.com/v1/embeddings"


def _skill_zip() -> bytes:
    skill_md = (
        "---\n"
        "name: mes-sop\n"
        "description: MES SOP 查询与报工指引。\n"
        "version: 1.0.0\n"
        "---\n\n# mes-sop\n"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mes-sop/SKILL.md", skill_md)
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
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme", org_id=ORG_ID)
        admin = create_user(conn, org_id, "admin1")
        alice = create_user(conn, org_id, "alice")
        bob = create_user(conn, org_id, "bob")
        auditor = create_user(conn, org_id, "auditor")
        assign_role(conn, admin, "builtin:org_admin")
        assign_role(conn, alice, "builtin:user")
        assign_role(conn, bob, "builtin:user")
        assign_role(conn, auditor, "builtin:auditor")
        sessions = {
            "admin": issue_session(conn, admin, idp="local", ttl_seconds=3600).token,
            "alice": issue_session(conn, alice, idp="local", ttl_seconds=3600).token,
            "bob": issue_session(conn, bob, idp="local", ttl_seconds=3600).token,
            "auditor": issue_session(conn, auditor, idp="local", ttl_seconds=3600).token,
        }
        pat = create_token(conn, user_id=alice, org_id=org_id, name="agent").token
        other = create_organization(conn, "Other", org_id=OTHER_ORG_ID)
        foreign = create_user(conn, other, "carol")
        assign_role(conn, foreign, "builtin:org_admin")
        foreign_session = issue_session(conn, foreign, idp="local", ttl_seconds=3600).token
    return {
        "org_id": org_id,
        "admin": admin,
        "alice": alice,
        "bob": bob,
        "auditor": auditor,
        "sessions": sessions,
        "pat": pat,
        "foreign_session": foreign_session,
    }


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _setup_org(client: TestClient, seeded: dict) -> dict:
    """Admin registers two models per kind, sources, MCP servers, skill, preset, releases, service token."""

    admin = _auth(seeded["sessions"]["admin"])
    models: dict[str, str] = {}
    for name, kind, roles in (
        ("qwen-plus", "chat", ["builtin:user"]),
        ("admin-chat", "chat", ["builtin:org_admin"]),
        ("restricted-chat", "chat", ["builtin:org_admin"]),
        ("emb-small", "embedding", []),
    ):
        created = client.post(
            "/models",
            json={
                "name": name,
                "provider": "dashscope",
                "upstream_url": EMBED_UPSTREAM if kind == "embedding" else CHAT_UPSTREAM,
                "kind": kind,
                "visible_roles": roles,
            },
            headers=admin,
        )
        assert created.status_code == 200, created.text
        models[name] = created.json()["model_id"]
    grant = client.post(
        "/resource-grants",
        json={
            "resource_type": "model",
            "resource_id": models["restricted-chat"],
            "principal_type": "user",
            "principal_id": seeded["alice"],
            "level": "access",
        },
        headers=admin,
    )
    assert grant.status_code == 201, grant.text

    visible_source = client.post(
        "/context-sources",
        json={"name": "工艺知识库", "kind": "builtin"},
        headers=admin,
    )
    assert visible_source.status_code == 201, visible_source.text
    hidden_source = client.post(
        "/context-sources",
        json={"name": "管理员知识库", "kind": "builtin", "visible_roles": ["builtin:org_admin"]},
        headers=admin,
    )
    assert hidden_source.status_code == 201, hidden_source.text

    visible_mcp = client.post(
        "/mcp-servers",
        json={"name": "docs-mcp", "transport": "http", "endpoint": "https://mcp.example.com/docs"},
        headers=admin,
    )
    assert visible_mcp.status_code == 201, visible_mcp.text
    hidden_mcp = client.post(
        "/mcp-servers",
        json={
            "name": "hidden-mcp",
            "transport": "http",
            "endpoint": "https://mcp.example.com/hidden",
            "visible_roles": ["builtin:org_admin"],
        },
        headers=admin,
    )
    assert hidden_mcp.status_code == 201, hidden_mcp.text

    upload = client.post(
        "/skills",
        content=_skill_zip(),
        headers={**admin, "Content-Type": "application/zip"},
    )
    assert upload.status_code == 201, upload.text
    skill_sha256 = upload.json()["sha256"]

    preset = client.post(
        "/presets",
        json={
            "name": "产线助手",
            "description": "产线异常处置助手",
            "system_prompt": "你是产线助手，请引用 SOP 回答。",
            "model": "qwen-plus",
            "skills": ["mes-sop"],
            "tools": ["terminal"],
            "context_sources": [visible_source.json()["source_id"], hidden_source.json()["source_id"]],
            "mcp_servers": [visible_mcp.json()["server_id"], hidden_mcp.json()["server_id"]],
        },
        headers=admin,
    )
    assert preset.status_code == 201, preset.text
    preset_id = preset.json()["preset_id"]
    assigned = client.post(
        f"/presets/{preset_id}/assignments",
        json={"target_type": "user", "target_id": seeded["alice"]},
        headers=admin,
    )
    assert assigned.status_code == 200, assigned.text

    stable = client.post(
        "/client-releases",
        json={
            "version": "0.3.0",
            "notes": "稳定版",
            "download_url": "https://dl.example.com/0.3.0.dmg",
            "sha256": "a" * 64,
        },
        headers=admin,
    )
    assert stable.status_code == 201, stable.text
    assert (
        client.post(
            f"/client-releases/{stable.json()['release']['id']}/status",
            json={"status": "active"},
            headers=admin,
        ).status_code
        == 200
    )
    canary = client.post(
        "/client-releases",
        json={
            "version": "0.3.1",
            "notes": "灰度版",
            "download_url": "https://dl.example.com/0.3.1.dmg",
            "sha256": "b" * 64,
        },
        headers=admin,
    )
    assert canary.status_code == 201, canary.text
    canary_id = canary.json()["release"]["id"]
    assert (
        client.post(
            f"/client-releases/{canary_id}/status",
            json={"status": "canary", "canary_percent": 20},
            headers=admin,
        ).status_code
        == 200
    )
    draft = client.post(
        "/client-releases",
        json={"version": "0.3.2", "notes": "草稿"},
        headers=admin,
    )
    assert draft.status_code == 201, draft.text
    assert (
        client.post(
            "/client-version-policy",
            json={"min_supported_version": "0.3.0"},
            headers=admin,
        ).status_code
        == 200
    )

    account = client.post(
        "/service-accounts",
        json={"name": "ci-bot", "roles": ["user"], "description": "CI 同步"},
        headers=admin,
    )
    assert account.status_code == 201, account.text
    service_account_id = account.json()["service_account_id"]
    token = client.post(
        f"/service-accounts/{service_account_id}/tokens",
        json={"name": "ci"},
        headers=admin,
    )
    assert token.status_code == 201, token.text

    return {
        "models": models,
        "visible_source": visible_source.json()["source_id"],
        "hidden_source": hidden_source.json()["source_id"],
        "visible_mcp": visible_mcp.json()["server_id"],
        "hidden_mcp": hidden_mcp.json()["server_id"],
        "skill_sha256": skill_sha256,
        "preset_id": preset_id,
        "canary_id": canary_id,
        "service_account_id": service_account_id,
        "service_token": token.json()["token"],
        "service_token_id": token.json()["token_id"],
    }


def test_bootstrap_bundle_for_session_and_pat(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    with TestClient(create_app(config)) as client:
        data = _setup_org(client, seeded)
        assert client.get("/me/bootstrap").status_code == 401
        assert (
            client.get("/me/bootstrap", headers=_auth(seeded["sessions"]["auditor"])).status_code
            == 403
        )

        alice_session = _auth(seeded["sessions"]["alice"])
        pat = _auth(seeded["pat"])
        response = client.get("/me/bootstrap", headers=alice_session)
        assert response.status_code == 200, response.text
        bundle = response.json()

        assert bundle["subject"] == {
            "id": seeded["alice"],
            "name": "alice",
            "org_id": ORG_ID,
            "idp": "local",
            "role_ids": ["builtin:user"],
        }

        # the preset fields mirror GET /me/preset exactly
        preset_view = client.get("/me/preset", headers=alice_session).json()
        assert bundle["preset"] == preset_view["preset"]
        assert bundle["resolved_context_sources"] == preset_view["resolved_context_sources"]
        assert bundle["resolved_mcp_servers"] == preset_view["resolved_mcp_servers"]
        assert bundle["resolved_from"] == preset_view["resolved_from"]
        assert bundle["preset"]["name"] == "产线助手"
        assert bundle["preset"]["system_prompt"] == "你是产线助手，请引用 SOP 回答。"
        assert bundle["preset"]["model"] == "qwen-plus"
        assert bundle["preset"]["skills"] == ["mes-sop"]
        assert bundle["preset"]["tools"] == ["terminal"]
        assert bundle["preset"]["context_sources"] == [data["visible_source"], data["hidden_source"]]
        assert bundle["preset"]["mcp_servers"] == [data["visible_mcp"], data["hidden_mcp"]]
        assert bundle["resolved_from"] == {
            "target_type": "user",
            "target_id": seeded["alice"],
            "target_label": "alice",
        }
        assert bundle["resolved_context_sources"] == [
            {"id": data["visible_source"], "name": "工艺知识库", "kind": "builtin"}
        ]
        assert bundle["resolved_mcp_servers"] == [
            {
                "id": data["visible_mcp"],
                "name": "docs-mcp",
                "transport": "http",
                "endpoint": "https://mcp.example.com/docs",
                "proxy_mode": "off",
            }
        ]

        # skills mirror GET /me/skills
        skill_view = client.get("/me/skills", headers=alice_session).json()
        assert bundle["skills"] == skill_view["skills"]
        assert [item["name"] for item in bundle["skills"]] == ["mes-sop"]
        assert bundle["skills"][0]["source"] == "preset"
        assert bundle["skills"][0]["version"] == "1.0.0"
        assert bundle["skills"][0]["sha256"] == data["skill_sha256"]

        # models: active chat visible by role or grant; embeddings excluded; no upstream URLs
        assert [item["name"] for item in bundle["models"]] == ["qwen-plus", "restricted-chat"]
        assert bundle["models"][0] == {
            "name": "qwen-plus",
            "display_name": "qwen-plus",
            "provider": "dashscope",
            "upstream_model": "qwen-plus",
        }
        for item in bundle["models"]:
            assert "upstream_url" not in item and "kind" not in item

        # client version policy + serving releases; the draft never appears
        assert bundle["client_version"] == {
            "min_supported_version": "0.3.0",
            "stable": {
                "version": "0.3.0",
                "notes": "稳定版",
                "download_url": "https://dl.example.com/0.3.0.dmg",
                "sha256": "a" * 64,
            },
            "canary": {
                "version": "0.3.1",
                "notes": "灰度版",
                "download_url": "https://dl.example.com/0.3.1.dmg",
                "sha256": "b" * 64,
            },
        }

        # a PAT gets the identical bundle apart from the auth method
        pat_bundle = client.get("/me/bootstrap", headers=pat).json()
        assert pat_bundle["subject"]["idp"] == "pat"
        assert pat_bundle["subject"]["id"] == seeded["alice"]
        for key in (
            "preset",
            "resolved_context_sources",
            "resolved_mcp_servers",
            "resolved_from",
            "skills",
            "models",
            "client_version",
        ):
            assert pat_bundle[key] == bundle[key]


def test_bootstrap_without_preset_and_service_token(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    with TestClient(create_app(config)) as client:
        data = _setup_org(client, seeded)
        bob = _auth(seeded["sessions"]["bob"])
        bob_bundle = client.get("/me/bootstrap", headers=bob).json()
        assert bob_bundle["subject"]["name"] == "bob"
        assert bob_bundle["subject"]["role_ids"] == ["builtin:user"]
        # /me/preset omits resolved arrays without a preset; bootstrap always carries them
        assert client.get("/me/preset", headers=bob).json() == {
            "preset": None,
            "resolved_from": None,
        }
        assert bob_bundle["preset"] is None and bob_bundle["resolved_from"] is None
        assert bob_bundle["resolved_context_sources"] == []
        assert bob_bundle["resolved_mcp_servers"] == []
        assert bob_bundle["skills"] == []
        assert [item["name"] for item in bob_bundle["models"]] == ["qwen-plus"]

        svc_headers = _auth(data["service_token"])
        svc_response = client.get("/me/bootstrap", headers=svc_headers)
        assert svc_response.status_code == 200, svc_response.text
        svc_bundle = svc_response.json()
        assert svc_bundle["subject"] == {
            "id": data["service_account_id"],
            "name": "ci-bot",
            "org_id": ORG_ID,
            "idp": "service",
            "role_ids": ["builtin:user"],
        }
        assert svc_bundle["preset"] is None
        assert svc_bundle["resolved_context_sources"] == []
        assert svc_bundle["resolved_mcp_servers"] == []
        assert svc_bundle["skills"] == []
        assert [item["name"] for item in svc_bundle["models"]] == ["qwen-plus"]
        # the service token remains off the management surface
        assert client.get("/service-accounts", headers=svc_headers).status_code == 401

        revoke = client.post(
            f"/service-accounts/{data['service_account_id']}/tokens/{data['service_token_id']}/revoke",
            headers=_auth(seeded["sessions"]["admin"]),
        )
        assert revoke.status_code == 200, revoke.text
        assert client.get("/me/bootstrap", headers=svc_headers).status_code == 401


def test_bootstrap_org_isolation_and_live_updates(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    with TestClient(create_app(config)) as client:
        data = _setup_org(client, seeded)
        foreign = client.get("/me/bootstrap", headers=_auth(seeded["foreign_session"]))
        assert foreign.status_code == 200, foreign.text
        foreign_bundle = foreign.json()
        assert foreign_bundle["subject"]["org_id"] == OTHER_ORG_ID
        assert foreign_bundle["preset"] is None
        assert foreign_bundle["models"] == []
        assert foreign_bundle["skills"] == []
        assert foreign_bundle["client_version"] == {
            "min_supported_version": None,
            "stable": None,
            "canary": None,
        }

        alice = _auth(seeded["sessions"]["alice"])
        admin = _auth(seeded["sessions"]["admin"])
        # disabling a model removes it from the next bundle
        assert (
            client.post(
                f"/models/{data['models']['qwen-plus']}/status",
                json={"status": "disabled"},
                headers=admin,
            ).status_code
            == 200
        )
        # updating the preset's mounted MCP list is visible at once
        assert (
            client.post(
                f"/presets/{data['preset_id']}",
                json={"mcp_servers": [data["visible_mcp"]]},
                headers=admin,
            ).status_code
            == 200
        )
        updated = client.get("/me/bootstrap", headers=alice).json()
        assert [item["name"] for item in updated["models"]] == ["restricted-chat"]
        assert updated["preset"]["mcp_servers"] == [data["visible_mcp"]]
        assert [item["id"] for item in updated["resolved_mcp_servers"]] == [data["visible_mcp"]]

        # promoting the canary to active and clearing the minimum policy
        assert (
            client.post(
                f"/client-releases/{data['canary_id']}/status",
                json={"status": "active"},
                headers=admin,
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/client-version-policy",
                json={"min_supported_version": ""},
                headers=admin,
            ).status_code
            == 200
        )
        version_state = client.get("/me/bootstrap", headers=alice).json()["client_version"]
        assert version_state["min_supported_version"] is None
        assert version_state["stable"]["version"] == "0.3.1"
        assert version_state["canary"] is None
