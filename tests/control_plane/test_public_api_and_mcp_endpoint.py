"""B7 remainder: external OpenAPI document and the platform MCP Server endpoint."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.config import VERSION
from control_plane.model_catalog import create_model
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session
from control_plane.tokens import create_token

ORG_ID = "org-acme"
UPSTREAM_CHAT = "https://llm.example.com/v1/chat/completions"
SOURCE_ENDPOINT = "https://kb.example/retrieve"
SOURCE_SECRET = "kb-secret-9876"

EXPECTED_DOCUMENTED_PATHS = {
    "/v1/models",
    "/v1/chat/completions",
    "/context/sources",
    "/context/sources/{source_id}/retrieve",
    "/context/tools",
    "/context/mcp/{server_id}/tools",
    "/context/mcp/{server_id}/call",
    "/me/preset",
    "/me/skills",
    "/me/bootstrap",
    "/devices/heartbeat",
    "/mcp",
}


class FakeRetrieveUpstream:
    """Fake context-source upstream; records every retrieval it receives."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.fail = False

    def __call__(self, url: str, payload: dict, headers: dict) -> dict:
        self.requests.append({"url": url, "payload": payload, "headers": dict(headers)})
        if self.fail:
            raise OSError("connection refused")
        return {"hits": [{"text": "首件检验：检验合格后录入", "score": 0.95, "source": "sop.md"}, "PLAIN"]}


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
        auditor = create_user(conn, org_id, "auditor")
        assign_role(conn, admin, "builtin:org_admin")
        assign_role(conn, alice, "builtin:user")
        assign_role(conn, auditor, "builtin:auditor")
        create_model(
            conn,
            org_id=org_id,
            name="qwen-plus",
            provider="dashscope",
            upstream_url=UPSTREAM_CHAT,
        )
        sessions = {
            "admin": issue_session(conn, admin, idp="local", ttl_seconds=3600).token,
            "alice": issue_session(conn, alice, idp="local", ttl_seconds=3600).token,
            "auditor": issue_session(conn, auditor, idp="local", ttl_seconds=3600).token,
        }
        pat = create_token(conn, user_id=alice, org_id=org_id, name="cli").token
    return {"org_id": org_id, "alice": alice, "sessions": sessions, "pat": pat}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _rpc(client: TestClient, token: str, message: dict, **kwargs):
    return client.post("/mcp", json=message, headers=_auth(token), **kwargs)


def _tool_call(client: TestClient, token: str, name: str, arguments: dict | None = None):
    params: dict = {"name": name}
    if arguments is not None:
        params["arguments"] = arguments
    return _rpc(client, token, {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": params})


def test_public_openapi_document_covers_the_gateway_surface(config: ControlPlaneConfig) -> None:
    application = create_app(config)
    with TestClient(application) as client:
        response = client.get("/public-api/openapi.json")
    assert response.status_code == 200
    document = response.json()
    assert document["openapi"] == "3.1.0"
    assert document["info"]["version"] == VERSION
    assert document["servers"] == [{"url": "/api", "description": "控制面（与控制台同源，经 /api 代理）"}]
    assert set(document["components"]["securitySchemes"]) == {"bearerAuth", "deviceToken"}
    assert document["security"] == [{"bearerAuth": []}]

    documented = {
        (path, method) for path, operations in document["paths"].items() for method in operations
    }
    assert {path for path, _ in documented} == EXPECTED_DOCUMENTED_PATHS
    assert ("/mcp", "post") in documented

    # contract: every documented endpoint is a real route on the application
    actual = {
        (route.path, method.lower())
        for route in application.routes
        if hasattr(route, "methods") and route.path
        for method in (route.methods or ())
    }
    assert documented - actual == set()

    mcp_call = document["paths"]["/context/mcp/{server_id}/call"]["post"]
    assert mcp_call["requestBody"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/McpCallRequest"
    )
    heartbeat = document["paths"]["/devices/heartbeat"]["post"]
    assert heartbeat["security"] == [{"deviceToken": []}]


def test_mcp_endpoint_platform_tools(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    admin = _auth(seeded["sessions"]["admin"])
    alice_auth = _auth(seeded["pat"])
    upstream = FakeRetrieveUpstream()
    application = create_app(config, context_transport=upstream)

    with TestClient(application) as client:
        source = client.post(
            "/context-sources",
            json={"name": "产品文档", "kind": "http", "endpoint_url": SOURCE_ENDPOINT, "secret": SOURCE_SECRET},
            headers=admin,
        )
        assert source.status_code == 201
        source_id = source.json()["source_id"]
        preset = client.post(
            "/presets",
            json={"name": "analyst", "system_prompt": "你是制造分析师", "model": "qwen-plus"},
            headers=admin,
        )
        assert preset.status_code == 201
        preset_id = preset.json()["preset_id"]
        assigned = client.post(
            f"/presets/{preset_id}/assignments",
            json={"target_type": "user", "target_id": seeded["alice"]},
            headers=admin,
        )
        assert assigned.status_code == 200
        account = client.post(
            "/service-accounts", json={"name": "ci-bot", "roles": ["user"]}, headers=admin
        )
        assert account.status_code == 201
        account_id = account.json()["service_account_id"]
        service_token = client.post(
            f"/service-accounts/{account_id}/tokens", json={"name": "ci"}, headers=admin
        )
        assert service_token.status_code == 201
        service_token = service_token.json()["token"]

        # --- auth ------------------------------------------------------------
        initialize = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
        assert client.post("/mcp", json=initialize).status_code == 401
        assert _rpc(client, seeded["sessions"]["auditor"], initialize).status_code == 403
        assert client.get("/mcp", headers=alice_auth).status_code == 405

        # --- handshake + protocol --------------------------------------------
        initialized = _rpc(client, seeded["pat"], initialize)
        assert initialized.status_code == 200
        result = initialized.json()["result"]
        assert result["protocolVersion"] == "2025-03-26"
        assert result["capabilities"] == {"tools": {"listChanged": False}}
        assert result["serverInfo"] == {"name": "linggen-enterprise", "version": VERSION}

        notified = _rpc(client, seeded["pat"], {"jsonrpc": "2.0", "method": "notifications/initialized"})
        assert notified.status_code == 202
        assert notified.content == b""

        ping = _rpc(client, seeded["pat"], {"jsonrpc": "2.0", "id": 2, "method": "ping"})
        assert ping.json() == {"jsonrpc": "2.0", "id": 2, "result": {}}

        listed = _rpc(client, seeded["pat"], {"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        tools = listed.json()["result"]["tools"]
        assert [tool["name"] for tool in tools] == [
            "list_models",
            "list_context_sources",
            "retrieve_context",
            "get_my_preset",
            "list_my_skills",
        ]
        assert all(tool["description"] and tool["inputSchema"]["type"] == "object" for tool in tools)
        retrieve_schema = next(tool for tool in tools if tool["name"] == "retrieve_context")["inputSchema"]
        assert retrieve_schema["required"] == ["source_id", "query"]

        # --- protocol errors -------------------------------------------------
        bad_method = _rpc(client, seeded["pat"], {"jsonrpc": "2.0", "id": 4, "method": "resources/list"})
        assert bad_method.json()["error"]["code"] == -32601
        bad_envelope = _rpc(client, seeded["pat"], {"jsonrpc": "1.0", "id": 4, "method": "ping"})
        assert bad_envelope.json()["error"]["code"] == -32600
        bad_json = client.post("/mcp", content=b"not-json", headers=alice_auth)
        assert bad_json.status_code == 400
        assert bad_json.json()["error"]["code"] == -32700
        unknown_tool = _tool_call(client, seeded["pat"], "drop_database", {})
        assert unknown_tool.json()["error"] == {"code": -32602, "message": "Unknown tool: drop_database"}
        bad_arguments = _rpc(
            client,
            seeded["pat"],
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "list_models", "arguments": [1, 2]},
            },
        )
        assert bad_arguments.json()["error"]["code"] == -32602

        # --- tool: list_models -----------------------------------------------
        models = _tool_call(client, seeded["pat"], "list_models", {})
        result = models.json()["result"]
        assert result["isError"] is False
        payload = result["structuredContent"]
        assert payload == {
            "models": [{"id": "qwen-plus", "owned_by": "dashscope", "display_name": "qwen-plus"}]
        }
        assert result["content"] == [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]

        # --- tool: list_context_sources --------------------------------------
        sources = _tool_call(client, seeded["pat"], "list_context_sources").json()["result"]
        assert sources["isError"] is False
        assert sources["structuredContent"] == {
            "sources": [{"id": source_id, "name": "产品文档", "kind": "http"}]
        }

        # --- tool: retrieve_context ------------------------------------------
        retrieved = _tool_call(
            client,
            seeded["pat"],
            "retrieve_context",
            {"source_id": source_id, "query": "首件检验 流程", "top_k": 3},
        ).json()["result"]
        assert retrieved["isError"] is False
        payload = retrieved["structuredContent"]
        assert payload["source_id"] == source_id
        assert payload["source_name"] == "产品文档"
        assert payload["kind"] == "http"
        assert payload["count"] == 2
        assert payload["hits"] == [
            {"text": "首件检验：检验合格后录入", "score": 0.95, "source": "sop.md"},
            {"text": "PLAIN", "score": None, "source": None},
        ]
        assert payload["raw"] == {
            "hits": [{"text": "首件检验：检验合格后录入", "score": 0.95, "source": "sop.md"}, "PLAIN"]
        }
        assert upstream.requests[0]["url"] == SOURCE_ENDPOINT
        assert upstream.requests[0]["payload"] == {"query": "首件检验 流程", "top_k": 3}
        assert upstream.requests[0]["headers"]["Authorization"] == f"Bearer {SOURCE_SECRET}"

        blank_query = _tool_call(
            client, seeded["pat"], "retrieve_context", {"source_id": source_id, "query": "   "}
        ).json()["result"]
        assert blank_query["isError"] is True
        assert "query must not be empty" in blank_query["content"][0]["text"]
        bad_top_k = _tool_call(
            client, seeded["pat"], "retrieve_context", {"source_id": source_id, "query": "x", "top_k": 0}
        ).json()["result"]
        assert bad_top_k["isError"] is True
        missing_source = _tool_call(
            client, seeded["pat"], "retrieve_context", {"source_id": "src_missing", "query": "x"}
        ).json()["result"]
        assert missing_source["isError"] is True
        assert missing_source["content"][0]["text"] == "context source not found"
        no_source_id = _tool_call(client, seeded["pat"], "retrieve_context", {"query": "x"}).json()["result"]
        assert no_source_id["isError"] is True
        assert no_source_id["content"][0]["text"] == "source_id is required"
        upstream.fail = True
        failed = _tool_call(
            client, seeded["pat"], "retrieve_context", {"source_id": source_id, "query": "x"}
        ).json()["result"]
        assert failed["isError"] is True
        assert failed["content"][0]["text"] == "context source endpoint failed"
        upstream.fail = False

        # --- tool: get_my_preset / list_my_skills ----------------------------
        preset_result = _tool_call(client, seeded["pat"], "get_my_preset", {}).json()["result"]
        assert preset_result["isError"] is False
        payload = preset_result["structuredContent"]
        assert payload["preset"]["id"] == preset_id
        assert payload["preset"]["name"] == "analyst"
        assert payload["preset"]["system_prompt"] == "你是制造分析师"
        assert payload["resolved_from"]["target_type"] == "user"
        skills = _tool_call(client, seeded["pat"], "list_my_skills", {}).json()["result"]
        assert skills["structuredContent"] == {"skills": []}

        # --- service account token works on the MCP endpoint too -------------
        svc_initialized = _rpc(client, service_token, initialize)
        assert svc_initialized.status_code == 200
        svc_models = _tool_call(client, service_token, "list_models", {}).json()["result"]
        assert svc_models["isError"] is False
        assert [item["id"] for item in svc_models["structuredContent"]["models"]] == ["qwen-plus"]
        svc_sources = _tool_call(client, service_token, "list_context_sources", {}).json()["result"]
        assert svc_sources["structuredContent"] == {
            "sources": [{"id": source_id, "name": "产品文档", "kind": "http"}]
        }

    # --- audit trail: tool calls logged, no query text -----------------------
    with database.connect() as conn:
        calls = conn.execute(
            "SELECT actor_id, target, detail_json FROM audit_events "
            "WHERE action = 'mcp_endpoint.call' ORDER BY rowid"
        ).fetchall()
        retrieves = conn.execute(
            "SELECT detail_json FROM audit_events WHERE action = 'context.retrieve' ORDER BY rowid"
        ).fetchall()
        use_count = conn.execute(
            "SELECT use_count FROM context_sources WHERE id = ?", (source_id,)
        ).fetchone()[0]
    targets = [row[1] for row in calls]
    assert "list_models" in targets and "retrieve_context" in targets and "get_my_preset" in targets
    assert any(json.loads(row[2])["is_error"] is True for row in calls if row[1] == "retrieve_context")
    assert any(json.loads(row[2])["is_error"] is False for row in calls if row[1] == "retrieve_context")
    assert any(row[0] == account_id for row in calls)  # service account call audited under its id
    details = "\n".join((row[2] or "") for row in calls) + "\n".join((row[0] or "") for row in retrieves)
    assert "首件检验" not in details
    assert any(json.loads(row[0]).get("via") == "mcp_endpoint" for row in retrieves)
    assert use_count == 1
