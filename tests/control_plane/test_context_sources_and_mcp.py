"""Enterprise context service: knowledge sources (B9) and MCP tool directory (B5)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.context_proxy import normalize_retrieve_response
from control_plane.rbac import assign_role, create_organization, create_user, has_permission
from control_plane.sessions import issue_session
from control_plane.tokens import create_token

KB_ENDPOINT = "https://kb.example.com/retrieve"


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
        org_id = create_organization(conn, "Acme")
        admin = create_user(conn, org_id, "admin1")
        alice = create_user(conn, org_id, "alice")
        auditor = create_user(conn, org_id, "auditor")
        assign_role(conn, admin, "builtin:org_admin")
        assign_role(conn, alice, "builtin:user")
        assign_role(conn, auditor, "builtin:auditor")
        sessions = {
            name: issue_session(conn, user_id, idp="local", ttl_seconds=3600).token
            for name, user_id in (("admin", admin), ("alice", alice), ("auditor", auditor))
        }
        pat = create_token(conn, user_id=alice, org_id=org_id, name="agent", expires_in_days=30).token
    return {
        "org_id": org_id,
        "admin": admin,
        "alice": alice,
        "auditor": auditor,
        "sessions": sessions,
        "pat": pat,
    }


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_admin_registers_a_source_and_an_agent_retrieves_through_the_proxy(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    seen: list[tuple[str, dict, dict]] = []

    def transport(url: str, payload: dict, headers: dict) -> dict:
        seen.append((url, payload, headers))
        return {
            "hits": [
                {"text": "报工流程：首件检验后录入", "score": 0.9, "source": "sop.md"},
                "plain string hit",
            ]
        }

    with TestClient(create_app(config, context_transport=transport)) as client:
        created = client.post(
            "/context-sources",
            json={
                "name": "产品文档",
                "kind": "http",
                "endpoint_url": KB_ENDPOINT,
                "secret": "kb-secret-9876",
            },
            headers=_auth(seeded["sessions"]["admin"]),
        )
        assert created.status_code == 201
        source_id = created.json()["source_id"]
        assert source_id.startswith("src_")

        inventory = client.get("/context-sources", headers=_auth(seeded["sessions"]["admin"]))
        assert inventory.status_code == 200
        listed = inventory.json()["sources"]
        assert len(listed) == 1
        entry = listed[0]
        assert entry["id"] == source_id
        assert entry["kind"] == "http"
        assert entry["endpoint_url"] == KB_ENDPOINT
        assert entry["has_secret"] is True
        assert entry["key_hint"] == "9876"
        assert entry["visible_roles"] == []
        assert entry["status"] == "active"
        # the plaintext secret never appears in any management response
        assert "kb-secret-9876" not in inventory.text
        assert "secret_ciphertext" not in inventory.text

        visible = client.get("/context/sources", headers=_auth(seeded["pat"]))
        assert visible.status_code == 200
        assert visible.json()["sources"] == [{"id": source_id, "name": "产品文档", "kind": "http"}]

        retrieved = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "  MES 报工流程  ", "top_k": 3},
            headers=_auth(seeded["sessions"]["alice"]),
        )
        assert retrieved.status_code == 200
        body = retrieved.json()
        assert body["source_id"] == source_id
        assert body["source_name"] == "产品文档"
        assert body["count"] == 2
        assert body["hits"] == [
            {"text": "报工流程：首件检验后录入", "score": 0.9, "source": "sop.md"},
            {"text": "plain string hit", "score": None, "source": None},
        ]
        assert seen == [
            (
                KB_ENDPOINT,
                {"query": "MES 报工流程", "top_k": 3},
                {"Content-Type": "application/json", "Authorization": "Bearer kb-secret-9876"},
            )
        ]

        with database.connect() as conn:
            use_count, last_used = conn.execute(
                "SELECT use_count, last_used_at FROM context_sources WHERE id = ?", (source_id,)
            ).fetchone()
            assert use_count == 1 and last_used is not None
            audit = conn.execute(
                "SELECT actor_id, org_id, detail_json FROM audit_events WHERE action = 'context.retrieve'"
            ).fetchall()
            assert len(audit) == 1
            assert audit[0][0] == seeded["alice"] and audit[0][1] == seeded["org_id"]
            assert "报工" not in (audit[0][2] or "")  # query text is never audited
            assert json.loads(audit[0][2])["hits"] == 2
            actions = {
                row[0]
                for row in conn.execute(
                    "SELECT action FROM audit_events WHERE action LIKE 'context_source.%'"
                )
            }
            assert "context_source.create" in actions


def test_ragflow_and_dify_sources_shape_the_upstream_request(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    seen: list[tuple[str, dict, dict]] = []
    replies: list[dict] = []

    def transport(url: str, payload: dict, headers: dict) -> dict:
        seen.append((url, payload, headers))
        return replies.pop(0)

    with TestClient(create_app(config, context_transport=transport)) as client:
        admin = _auth(seeded["sessions"]["admin"])
        missing_options = client.post(
            "/context-sources",
            json={"name": "rf-bad", "kind": "ragflow", "endpoint_url": "https://ragflow.example/api/v1/retrieval"},
            headers=admin,
        )
        assert missing_options.status_code == 400
        assert "dataset_ids" in missing_options.json()["detail"]

        ragflow = client.post(
            "/context-sources",
            json={
                "name": "ragflow-kb",
                "kind": "ragflow",
                "endpoint_url": "https://ragflow.example/api/v1/retrieval",
                "secret": "rf-key",
                "options": {"dataset_ids": ["ds-1", "ds-2"]},
            },
            headers=admin,
        )
        assert ragflow.status_code == 201
        dify = client.post(
            "/context-sources",
            json={
                "name": "dify-kb",
                "kind": "dify",
                "endpoint_url": "https://dify.example/v1/datasets/ds-9/retrieve",
                "options": {"retrieval_model": {"search_method": "semantic_search"}},
            },
            headers=admin,
        )
        assert dify.status_code == 201
        ragflow_id = ragflow.json()["source_id"]
        dify_id = dify.json()["source_id"]

        replies.append(
            {
                "code": 0,
                "data": {
                    "chunks": [
                        {
                            "content": "chunk-a",
                            "similarity": 0.77,
                            "document_keyword": "manual.pdf",
                        }
                    ]
                },
            }
        )
        got = client.post(
            f"/context/sources/{ragflow_id}/retrieve",
            json={"query": "设备点检", "top_k": 4},
            headers=_auth(seeded["sessions"]["alice"]),
        )
        assert got.status_code == 200
        assert got.json()["hits"] == [{"text": "chunk-a", "score": 0.77, "source": "manual.pdf"}]

        replies.append(
            {
                "records": [
                    {
                        "segment": {"content": "seg-1", "document": {"name": "handbook"}},
                        "score": 0.5,
                    }
                ]
            }
        )
        got = client.post(
            f"/context/sources/{dify_id}/retrieve",
            json={"query": "安全规范", "top_k": 6},
            headers=_auth(seeded["sessions"]["alice"]),
        )
        assert got.status_code == 200
        assert got.json()["hits"] == [{"text": "seg-1", "score": 0.5, "source": "handbook"}]

        assert seen[0][1] == {
            "question": "设备点检",
            "dataset_ids": ["ds-1", "ds-2"],
            "top_k": 4,
        }
        assert seen[0][2]["Authorization"] == "Bearer rf-key"
        assert seen[1][1] == {
            "query": "安全规范",
            "retrieval_model": {"search_method": "semantic_search", "top_k": 6},
        }
        assert "Authorization" not in seen[1][2]  # dify source has no secret


def test_visibility_status_and_org_scope_gate_who_sees_and_retrieves(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)

    def transport(url: str, payload: dict, headers: dict) -> dict:
        return {"hits": []}

    with TestClient(create_app(config, context_transport=transport)) as client:
        admin = _auth(seeded["sessions"]["admin"])
        alice = _auth(seeded["sessions"]["alice"])

        bad_role = client.post(
            "/context-sources",
            json={
                "name": "bad-role",
                "kind": "http",
                "endpoint_url": KB_ENDPOINT,
                "visible_roles": ["no-such-role"],
            },
            headers=admin,
        )
        assert bad_role.status_code == 400

        restricted = client.post(
            "/context-sources",
            json={
                "name": "admin-only",
                "kind": "http",
                "endpoint_url": KB_ENDPOINT,
                "visible_roles": ["builtin:org_admin"],
            },
            headers=admin,
        )
        assert restricted.status_code == 201
        restricted_id = restricted.json()["source_id"]

        assert client.get("/context/sources", headers=alice).json()["sources"] == []
        assert (
            client.post(
                f"/context/sources/{restricted_id}/retrieve",
                json={"query": "x"},
                headers=alice,
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/context/sources/{restricted_id}/retrieve",
                json={"query": "x"},
                headers=admin,
            ).status_code
            == 200
        )

        disabled = client.post(
            f"/context-sources/{restricted_id}/status",
            json={"status": "disabled"},
            headers=admin,
        )
        assert disabled.status_code == 200
        assert (
            client.post(
                f"/context/sources/{restricted_id}/retrieve",
                json={"query": "x"},
                headers=admin,
            ).status_code
            == 404
        )
        assert client.get("/context/sources", headers=admin).json()["sources"] == []

        assert (
            client.post(
                "/context/sources/src_missing/retrieve",
                json={"query": "x"},
                headers=admin,
            ).status_code
            == 404
        )
        unknown_status = client.post(
            "/context-sources/src_missing/status", json={"status": "disabled"}, headers=admin
        )
        assert unknown_status.status_code == 404


def test_gateway_surface_requires_agent_use_and_management_needs_context_manage(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)

    def transport(url: str, payload: dict, headers: dict) -> dict:
        return {"hits": []}

    with TestClient(create_app(config, context_transport=transport)) as client:
        admin = _auth(seeded["sessions"]["admin"])
        auditor = _auth(seeded["sessions"]["auditor"])
        alice = _auth(seeded["sessions"]["alice"])
        pat = _auth(seeded["pat"])
        source_id = client.post(
            "/context-sources",
            json={"name": "kb", "kind": "http", "endpoint_url": KB_ENDPOINT},
            headers=admin,
        ).json()["source_id"]

        # no agent.use → 403 on the gateway surface
        assert client.get("/context/sources", headers=auditor).status_code == 403
        assert (
            client.post(
                f"/context/sources/{source_id}/retrieve", json={"query": "x"}, headers=auditor
            ).status_code
            == 403
        )
        assert client.get("/context/tools", headers=auditor).status_code == 403

        # a PAT works on the gateway surface...
        assert client.get("/context/sources", headers=pat).status_code == 200
        assert (
            client.post(
                f"/context/sources/{source_id}/retrieve", json={"query": "x"}, headers=pat
            ).status_code
            == 200
        )
        # ...but never on management routes
        assert client.get("/context-sources", headers=pat).status_code == 401
        assert (
            client.post(
                "/context-sources",
                json={"name": "kb2", "kind": "http", "endpoint_url": KB_ENDPOINT},
                headers=pat,
            ).status_code
            == 401
        )
        assert client.get("/mcp-servers", headers=pat).status_code == 401

        # plain user lacks context.manage
        assert client.get("/context-sources", headers=alice).status_code == 403
        assert (
            client.post(
                "/context-sources",
                json={"name": "kb3", "kind": "http", "endpoint_url": KB_ENDPOINT},
                headers=alice,
            ).status_code
            == 403
        )
        assert client.get("/context-sources").status_code == 401

        with database.connect() as conn:
            assert has_permission(conn, seeded["admin"], "context.manage") is True
            assert has_permission(conn, seeded["alice"], "context.manage") is False
            assert has_permission(conn, seeded["auditor"], "context.manage") is False


def test_retrieval_validates_input_and_maps_upstream_failures(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    mode = {"fail": True}

    def transport(url: str, payload: dict, headers: dict) -> dict:
        if mode["fail"]:
            raise OSError("connection refused")
        return {"unexpected": "shape"}

    with TestClient(create_app(config, context_transport=transport)) as client:
        admin = _auth(seeded["sessions"]["admin"])
        alice = _auth(seeded["sessions"]["alice"])
        source_id = client.post(
            "/context-sources",
            json={"name": "kb", "kind": "http", "endpoint_url": KB_ENDPOINT},
            headers=admin,
        ).json()["source_id"]

        for payload in (
            {"query": "   "},
            {"query": "x" * 4001},
            {"query": "ok", "top_k": 0},
            {"query": "ok", "top_k": 21},
        ):
            assert (
                client.post(
                    f"/context/sources/{source_id}/retrieve", json=payload, headers=alice
                ).status_code
                == 400
            )

        failed = client.post(
            f"/context/sources/{source_id}/retrieve", json={"query": "ok"}, headers=alice
        )
        assert failed.status_code == 502
        assert failed.json()["detail"] == "context source endpoint failed"

        mode["fail"] = False
        shaped = client.post(
            f"/context/sources/{source_id}/retrieve", json={"query": "ok"}, headers=alice
        )
        assert shaped.status_code == 200
        assert shaped.json()["count"] == 0
        assert shaped.json()["hits"] == []

    assert normalize_retrieve_response("ragflow", {"data": "nope"}) == []
    assert normalize_retrieve_response("dify", None) == []
    assert normalize_retrieve_response("http", {"whatever": 1}) == []
    assert normalize_retrieve_response("ragflow", {"data": {"chunks": [{"content": "c"}]}}) == [
        {"text": "c", "score": None, "source": None}
    ]


def test_source_update_changes_metadata_visibility_and_secret(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)

    def transport(url: str, payload: dict, headers: dict) -> dict:
        return {"hits": []}

    with TestClient(create_app(config, context_transport=transport)) as client:
        admin = _auth(seeded["sessions"]["admin"])
        source_id = client.post(
            "/context-sources",
            json={
                "name": "kb",
                "kind": "http",
                "endpoint_url": KB_ENDPOINT,
                "secret": "first-secret-1111",
            },
            headers=admin,
        ).json()["source_id"]

        updated = client.post(
            f"/context-sources/{source_id}",
            json={
                "name": "kb-renamed",
                "endpoint_url": "https://kb2.example.com/retrieve",
                "secret": "rotated-secret-2222",
                "visible_roles": ["builtin:org_admin"],
            },
            headers=admin,
        )
        assert updated.status_code == 200
        entry = client.get("/context-sources", headers=admin).json()["sources"][0]
        assert entry["name"] == "kb-renamed"
        assert entry["endpoint_url"] == "https://kb2.example.com/retrieve"
        assert entry["key_hint"] == "2222"
        assert entry["visible_roles"] == ["builtin:org_admin"]

        cleared = client.post(
            f"/context-sources/{source_id}", json={"secret": ""}, headers=admin
        )
        assert cleared.status_code == 200
        entry = client.get("/context-sources", headers=admin).json()["sources"][0]
        assert entry["has_secret"] is False and entry["key_hint"] == ""

        bad_kind = client.post(
            f"/context-sources/{source_id}", json={"kind": "ragflow"}, headers=admin
        )
        assert bad_kind.status_code == 400  # ragflow needs options.dataset_ids

        assert (
            client.post(
                "/context-sources/src_missing", json={"name": "x"}, headers=admin
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/context-sources/{source_id}/status", json={"status": "bogus"}, headers=admin
            ).status_code
            == 400
        )
        assert (
            client.post("/context-sources", json={
                "name": "kb-renamed", "kind": "http", "endpoint_url": KB_ENDPOINT
            }, headers=admin).status_code == 400
        )  # duplicate name in the same org


def test_mcp_tool_directory_visibility_and_validation(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)

    with TestClient(create_app(config)) as client:
        admin = _auth(seeded["sessions"]["admin"])
        alice = _auth(seeded["sessions"]["alice"])

        stdio = client.post(
            "/mcp-servers",
            json={
                "name": "filesystem",
                "transport": "stdio",
                "endpoint": "npx -y @modelcontextprotocol/server-filesystem /data",
                "description": "共享盘文件读写",
            },
            headers=admin,
        )
        assert stdio.status_code == 201
        sse = client.post(
            "/mcp-servers",
            json={
                "name": "oa-sse",
                "transport": "sse",
                "endpoint": "https://mcp.example.com/sse",
                "visible_roles": ["builtin:org_admin"],
            },
            headers=admin,
        )
        assert sse.status_code == 201

        assert client.post(
            "/mcp-servers",
            json={"name": "bad-sse", "transport": "sse", "endpoint": "not-a-url"},
            headers=admin,
        ).status_code == 400
        assert client.post(
            "/mcp-servers",
            json={"name": "bad-transport", "transport": "grpc", "endpoint": "x"},
            headers=admin,
        ).status_code == 400
        assert client.post(
            "/mcp-servers",
            json={"name": "filesystem", "transport": "stdio", "endpoint": "x"},
            headers=admin,
        ).status_code == 400

        # alice sees only the org-wide server; admin sees both
        tools = client.get("/context/tools", headers=alice).json()["tools"]
        assert [tool["name"] for tool in tools] == ["filesystem"]
        assert set(tools[0]) == {"id", "name", "transport", "endpoint", "description", "proxy_mode"}
        assert tools[0]["proxy_mode"] == "off"
        assert tools[0]["transport"] == "stdio"
        admin_tools = client.get("/context/tools", headers=admin).json()["tools"]
        assert [tool["name"] for tool in admin_tools] == ["filesystem", "oa-sse"]

        inventory = client.get("/mcp-servers", headers=admin).json()["servers"]
        assert len(inventory) == 2
        assert all("visible_roles" in server and "status" in server for server in inventory)

        server_id = inventory[0]["id"]
        updated = client.post(
            f"/mcp-servers/{server_id}", json={"description": "已更新"}, headers=admin
        )
        assert updated.status_code == 200
        assert (
            client.post(f"/mcp-servers/{server_id}/status", json={"status": "disabled"}, headers=admin)
            .status_code
            == 200
        )
        assert [tool["name"] for tool in client.get("/context/tools", headers=admin).json()["tools"]] == [
            "oa-sse"
        ]
        assert (
            client.post("/mcp-servers/mcp_missing", json={"description": "x"}, headers=admin).status_code
            == 404
        )
        assert (
            client.post(f"/mcp-servers/{server_id}/status", json={"status": "x"}, headers=admin).status_code
            == 400
        )
        # plain users cannot manage the directory
        assert (
            client.post(
                "/mcp-servers",
                json={"name": "nope", "transport": "stdio", "endpoint": "x"},
                headers=alice,
            ).status_code
            == 403
        )
