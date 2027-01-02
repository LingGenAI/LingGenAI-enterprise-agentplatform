"""B5 remainder: control-plane read-only MCP proxy (JSON-RPC over HTTP)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.mcp_proxy import McpHttpResponse
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session
from control_plane.tokens import create_token

ORG_ID = "org-acme"


class FakeMcpServer:
    """Fake MCP HTTP endpoint; records every JSON-RPC POST it receives."""

    def __init__(self, *, session: bool = False, sse: bool = False) -> None:
        self.session = session
        self.sse = sse
        self.requests: list[dict] = []
        self.tools = [
            {
                "name": "read_table",
                "description": "query rows",
                "inputSchema": {"type": "object", "properties": {"table": {"type": "string"}}},
                "annotations": {"readOnlyHint": True},
            },
            {
                "name": "write_row",
                "description": "insert a row",
                "inputSchema": {"type": "object"},
                "annotations": {"readOnlyHint": False},
            },
            {"name": "legacy_query", "description": "unannotated", "inputSchema": {}},
            {"name": "delete_all", "description": "unannotated danger", "inputSchema": {}},
            {
                "name": "read_error",
                "description": "fails upstream",
                "inputSchema": {},
                "annotations": {"readOnlyHint": True},
            },
        ]
        self.fail_transport = False
        self.fail_initialize = False
        self.session_id = "sess-abc123"

    def transport(self, url: str, payload: dict, headers: dict) -> McpHttpResponse:
        self.requests.append({"url": url, "payload": payload, "headers": dict(headers)})
        if self.fail_transport:
            raise OSError("connection refused")
        method = payload.get("method")
        if method == "initialize":
            if self.fail_initialize:
                return self._json(
                    {"jsonrpc": "2.0", "id": payload["id"], "error": {"code": -32000, "message": "auth failed"}}
                )
            out_headers = {"content-type": "application/json"}
            if self.session:
                out_headers["mcp-session-id"] = self.session_id
            return McpHttpResponse(
                200,
                out_headers,
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": payload["id"],
                        "result": {
                            "protocolVersion": "2025-03-26",
                            "capabilities": {"tools": {}},
                            "serverInfo": {"name": "fake", "version": "0.1"},
                        },
                    }
                ),
            )
        if self.session and headers.get("Mcp-Session-Id") != self.session_id:
            return self._json(
                {"jsonrpc": "2.0", "id": payload.get("id"), "error": {"code": -32000, "message": "session required"}}
            )
        if method == "notifications/initialized":
            return McpHttpResponse(202, {}, "")
        if method == "tools/list":
            return self._result(payload["id"], {"tools": self.tools})
        if method == "tools/call":
            name = payload["params"]["name"]
            if name == "read_error":
                return self._json(
                    {"jsonrpc": "2.0", "id": payload["id"], "error": {"code": -32603, "message": "backend exploded"}}
                )
            arguments = payload["params"].get("arguments") or {}
            return self._result(
                payload["id"],
                {
                    "content": [{"type": "text", "text": json.dumps({"tool": name, "args": arguments})}],
                    "isError": False,
                },
            )
        return self._json(
            {"jsonrpc": "2.0", "id": payload.get("id"), "error": {"code": -32601, "message": "Method not found"}}
        )

    def _json(self, message: dict) -> McpHttpResponse:
        if self.sse:
            body = "event: message\ndata: " + json.dumps(message) + "\n\n"
            return McpHttpResponse(200, {"content-type": "text/event-stream"}, body)
        return McpHttpResponse(200, {"content-type": "application/json"}, json.dumps(message))

    def _result(self, request_id: int, result: dict) -> McpHttpResponse:
        return self._json({"jsonrpc": "2.0", "id": request_id, "result": result})

    def methods(self) -> list[str]:
        return [entry["payload"].get("method") for entry in self.requests]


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
        tokens = {
            "admin": issue_session(conn, admin, idp="local", ttl_seconds=3600).token,
            "alice": issue_session(conn, alice, idp="local", ttl_seconds=3600).token,
            "auditor": issue_session(conn, auditor, idp="local", ttl_seconds=3600).token,
        }
        pat = create_token(conn, user_id=alice, org_id=org_id, name="cli").token
    return {
        "admin": admin,
        "alice": alice,
        "auditor": auditor,
        "tokens": tokens,
        "pat": pat,
    }


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _find_server(client: TestClient, admin: dict, server_id: str) -> dict:
    servers = client.get("/mcp-servers", headers=admin).json()["servers"]
    return next(item for item in servers if item["id"] == server_id)


def _create_server(client: TestClient, admin: str, **overrides) -> str:
    payload = {
        "name": "ops-db",
        "transport": "http",
        "endpoint": "https://mcp.example.com/mcp",
        "description": "生产库只读工具",
        **overrides,
    }
    response = client.post("/mcp-servers", json=payload, headers=_auth(admin))
    assert response.status_code == 201, response.text
    return response.json()["server_id"]


def test_mcp_proxy_read_only_tools_and_call(
    config: ControlPlaneConfig, database: Database
) -> None:
    fake = FakeMcpServer()
    seeded = _seed(database)
    admin = _auth(seeded["tokens"]["admin"])
    pat = _auth(seeded["pat"])

    with TestClient(create_app(config, mcp_transport=fake.transport)) as client:
        server_id = _create_server(client, seeded["tokens"]["admin"], secret="mcp-secret-token")

        # registry defaults: directory-only, secret hidden behind hint
        listing = client.get("/mcp-servers", headers=admin).json()["servers"]
        assert len(listing) == 1
        entry = listing[0]
        assert entry["proxy_mode"] == "off"
        assert entry["has_secret"] is True and entry["key_hint"] == "oken"
        assert entry["read_only_tools"] == []
        assert entry["use_count"] == 0 and entry["last_used_at"] is None
        assert "secret" not in entry and "secret_ciphertext" not in entry

        # proxy_mode is refused on non-http transports and for unknown modes
        assert (
            client.post(
                "/mcp-servers",
                json={"name": "local-fs", "transport": "stdio", "endpoint": "npx -y fs", "proxy_mode": "read_only"},
                headers=admin,
            ).status_code
            == 400
        )
        local_id = client.post(
            "/mcp-servers",
            json={"name": "local-fs", "transport": "stdio", "endpoint": "npx -y fs"},
            headers=admin,
        ).json()["server_id"]
        assert (
            client.post(f"/mcp-servers/{local_id}", json={"proxy_mode": "read_only"}, headers=admin).status_code
            == 400
        )

        # proxy off: gateway is told the proxy is not enabled
        blocked_off = client.get(f"/context/mcp/{server_id}/tools", headers=pat)
        assert blocked_off.status_code == 409
        assert "proxy_mode" in blocked_off.json()["detail"]
        assert fake.requests == []

        # enable read-only proxying with an allow-list for unannotated tools
        bad_mode = client.post(f"/mcp-servers/{server_id}", json={"proxy_mode": "write"}, headers=admin)
        assert bad_mode.status_code == 400
        bad_tool = client.post(
            f"/mcp-servers/{server_id}", json={"read_only_tools": ["legacy_query", "bad name!"]}, headers=admin
        )
        assert bad_tool.status_code == 400
        enabled = client.post(
            f"/mcp-servers/{server_id}",
            json={"proxy_mode": "read_only", "read_only_tools": ["legacy_query", "legacy_query"]},
            headers=admin,
        )
        assert enabled.status_code == 200, enabled.text
        entry = _find_server(client, admin, server_id)
        assert entry["proxy_mode"] == "read_only" and entry["read_only_tools"] == ["legacy_query"]

        # tools/list feeds initialize then tools/list with the server-side credential
        tools_response = client.get(f"/context/mcp/{server_id}/tools", headers=pat)
        assert tools_response.status_code == 200, tools_response.text
        tools_body = tools_response.json()
        assert tools_body["server_id"] == server_id and tools_body["server_name"] == "ops-db"
        assert tools_body["read_only_only"] is True
        assert tools_body["count"] == 3 and tools_body["hidden_tools"] == 2
        names = [tool["name"] for tool in tools_body["tools"]]
        assert names == ["read_table", "legacy_query", "read_error"]
        read_table = tools_body["tools"][0]
        assert set(read_table) == {"name", "description", "input_schema", "read_only"}
        assert read_table["read_only"] is True
        assert read_table["input_schema"]["properties"]["table"]["type"] == "string"
        assert fake.methods() == ["initialize", "tools/list"]
        assert fake.requests[0]["headers"]["Authorization"] == "Bearer mcp-secret-token"
        assert "text/event-stream" in fake.requests[0]["headers"]["Accept"]
        assert "MCP-Session-Id" not in fake.requests[0]["headers"]

        # tools/call: re-lists, forwards the annotated read-only tool, audits without argument values
        called = client.post(
            f"/context/mcp/{server_id}/call",
            json={"tool": "read_table", "arguments": {"table": "orders"}},
            headers=pat,
        )
        assert called.status_code == 200, called.text
        body = called.json()
        assert body["tool"] == "read_table" and body["is_error"] is False
        assert json.loads(body["result"]["content"][0]["text"]) == {
            "tool": "read_table",
            "args": {"table": "orders"},
        }
        call_requests = [r for r in fake.requests if r["payload"].get("method") == "tools/call"]
        assert call_requests[-1]["payload"]["params"] == {
            "name": "read_table",
            "arguments": {"table": "orders"},
        }
        with database.connect() as conn:
            rows = conn.execute(
                "SELECT detail_json FROM audit_events WHERE action = 'mcp.tool_call' ORDER BY rowid"
            ).fetchall()
            assert len(rows) == 1
            detail = json.loads(rows[0][0])
            assert detail["tool"] == "read_table" and detail["server"] == "ops-db"
            assert detail["is_error"] is False and detail["arguments_bytes"] > 0
            assert "orders" not in rows[0][0]

        # non-read-only tools are refused and never forwarded upstream
        fake.requests.clear()
        for denied in ("write_row", "delete_all"):
            response = client.post(
                f"/context/mcp/{server_id}/call", json={"tool": denied}, headers=pat
            )
            assert response.status_code == 403, response.text
            assert "read-only" in response.json()["detail"]
            assert denied in response.json()["detail"]
            assert "tools/call" not in fake.methods()
        ghost = client.post(f"/context/mcp/{server_id}/call", json={"tool": "ghost"}, headers=pat)
        assert ghost.status_code == 404
        assert client.post(f"/context/mcp/{server_id}/call", json={"tool": "write_row"}, headers=pat).status_code == 403

        # allow-listed unannotated tool is forwarded; upstream JSON-RPC error is 502
        allowed = client.post(
            f"/context/mcp/{server_id}/call", json={"tool": "legacy_query"}, headers=pat
        )
        assert allowed.status_code == 200
        upstream_error = client.post(
            f"/context/mcp/{server_id}/call", json={"tool": "read_error"}, headers=pat
        )
        assert upstream_error.status_code == 502
        assert "backend exploded" in upstream_error.json()["detail"]

        # use_count only counts successful forwards (read_table + legacy_query)
        entry = _find_server(client, admin, server_id)
        assert entry["use_count"] == 2 and entry["last_used_at"] is not None

        # payload validation
        for payload in (
            {"tool": ""},
            {"tool": "x" * 200},
            {"tool": "read_table", "arguments": {"blob": "x" * 70000}},
        ):
            assert (
                client.post(f"/context/mcp/{server_id}/call", json=payload, headers=pat).status_code
                == 400
            )

        # auth and visibility: session without agent.use is 403, no token 401
        assert client.get(f"/context/mcp/{server_id}/tools").status_code == 401
        assert client.get(f"/context/mcp/{server_id}/tools", headers=_auth(seeded["tokens"]["auditor"])).status_code == 403
        assert (
            client.post(
                f"/mcp-servers/{server_id}",
                json={"visible_roles": ["auditor"]},
                headers=admin,
            ).status_code
            == 200
        )
        assert client.get(f"/context/mcp/{server_id}/tools", headers=pat).status_code == 404
        assert (
            client.post(f"/mcp-servers/{server_id}", json={"visible_roles": []}, headers=admin).status_code
            == 200
        )
        assert client.get(f"/context/mcp/{server_id}/tools", headers=pat).status_code == 200
        assert (
            client.post(f"/mcp-servers/{server_id}/status", json={"status": "disabled"}, headers=admin).status_code
            == 200
        )
        assert client.get(f"/context/mcp/{server_id}/tools", headers=pat).status_code == 404
        assert (
            client.post(f"/mcp-servers/{server_id}/status", json={"status": "active"}, headers=admin).status_code
            == 200
        )

        # a non-http row claiming read_only is still refused as not proxied
        with database.connect() as conn, conn:
            conn.execute(
                "UPDATE mcp_servers SET transport = 'sse', proxy_mode = 'read_only' WHERE id = ?",
                (local_id,),
            )
        not_proxied = client.get(f"/context/mcp/{local_id}/tools", headers=pat)
        assert not_proxied.status_code == 409
        assert "not proxied" in not_proxied.json()["detail"]
        with database.connect() as conn, conn:
            conn.execute(
                "UPDATE mcp_servers SET transport = 'stdio', proxy_mode = 'off' WHERE id = ?",
                (local_id,),
            )

        # gateway discovery carries proxy_mode
        tools = client.get("/context/tools", headers=pat).json()["tools"]
        assert {item["name"]: item["proxy_mode"] for item in tools} == {
            "ops-db": "read_only",
            "local-fs": "off",
        }


def test_mcp_proxy_session_handshake_sse_and_errors(
    config: ControlPlaneConfig, database: Database
) -> None:
    fake = FakeMcpServer(session=True)
    seeded = _seed(database)
    admin = _auth(seeded["tokens"]["admin"])
    pat = _auth(seeded["pat"])

    with TestClient(create_app(config, mcp_transport=fake.transport)) as client:
        server_id = _create_server(
            client, seeded["tokens"]["admin"], name="session-db", proxy_mode="read_only"
        )
        # empty allow-list: only readOnlyHint tools are forwarded
        tools = client.get(f"/context/mcp/{server_id}/tools", headers=pat).json()
        assert [tool["name"] for tool in tools["tools"]] == ["read_table", "read_error"]
        assert tools["hidden_tools"] == 3
        # session flow: initialize (no session header) → notifications/initialized → tools/list
        assert fake.methods() == ["initialize", "notifications/initialized", "tools/list"]
        assert "Mcp-Session-Id" not in fake.requests[0]["headers"]
        assert fake.requests[1]["headers"]["Mcp-Session-Id"] == "sess-abc123"
        assert fake.requests[2]["headers"]["Mcp-Session-Id"] == "sess-abc123"
        assert fake.requests[2]["headers"]["MCP-Protocol-Version"] == "2025-03-26"

        called = client.post(
            f"/context/mcp/{server_id}/call", json={"tool": "read_table"}, headers=pat
        )
        assert called.status_code == 200, called.text
        call_request = fake.requests[-1]
        assert call_request["payload"]["method"] == "tools/call"
        assert call_request["headers"]["Mcp-Session-Id"] == "sess-abc123"
        ids = [entry["payload"].get("id") for entry in fake.requests if "id" in entry["payload"]]
        # each proxied gateway call is its own MCP session: ids restart per call and increase within it
        assert ids == [1, 2, 1, 2, 3]

        # upstream result flagged isError is surfaced without turning into a 502
        fake.tools.append(
            {"name": "read_is_error", "description": "returns isError", "annotations": {"readOnlyHint": True}}
        )
        original_transport = fake.transport

        def error_result_transport(url: str, payload: dict, headers: dict) -> McpHttpResponse:
            if payload.get("method") == "tools/call" and payload["params"]["name"] == "read_is_error":
                fake.requests.append({"url": url, "payload": payload, "headers": dict(headers)})
                return McpHttpResponse(
                    200,
                    {"content-type": "application/json"},
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": payload["id"],
                            "result": {"isError": True, "content": [{"type": "text", "text": "boom"}]},
                        }
                    ),
                )
            return original_transport(url, payload, headers)

        with TestClient(create_app(config, mcp_transport=error_result_transport)) as sse_client:
            errored = sse_client.post(
                f"/context/mcp/{server_id}/call", json={"tool": "read_is_error"}, headers=pat
            )
            assert errored.status_code == 200, errored.text
            assert errored.json()["is_error"] is True

        # transport failure → 502
        fake.fail_transport = True
        failed = client.get(f"/context/mcp/{server_id}/tools", headers=pat)
        assert failed.status_code == 502 and failed.json()["detail"] == "MCP server endpoint failed"
        fake.fail_transport = False

        # initialize JSON-RPC error → 502 carrying the upstream message
        fake.fail_initialize = True
        init_failed = client.get(f"/context/mcp/{server_id}/tools", headers=pat)
        assert init_failed.status_code == 502
        assert "auth failed" in init_failed.json()["detail"]
        fake.fail_initialize = False

    # SSE-encoded responses parse the same way
    sse_fake = FakeMcpServer(session=False, sse=True)
    with TestClient(create_app(config, mcp_transport=sse_fake.transport)) as sse_client:
        sse_tools = sse_client.get(f"/context/mcp/{server_id}/tools", headers=pat)
        assert sse_tools.status_code == 200, sse_tools.text
        assert [tool["name"] for tool in sse_tools.json()["tools"]] == ["read_table", "read_error"]
        sse_call = sse_client.post(
            f"/context/mcp/{server_id}/call", json={"tool": "read_table", "arguments": {}}, headers=pat
        )
        assert sse_call.status_code == 200 and sse_call.json()["is_error"] is False

    # malformed upstream bodies → 502 invalid response
    def garbage_transport(url: str, payload: dict, headers: dict) -> McpHttpResponse:
        if payload.get("method") == "initialize":
            return McpHttpResponse(
                200,
                {"content-type": "application/json"},
                json.dumps({"jsonrpc": "2.0", "id": payload["id"], "result": {"protocolVersion": "x"}}),
            )
        return McpHttpResponse(200, {"content-type": "application/json"}, "not json at all")

    with TestClient(create_app(config, mcp_transport=garbage_transport)) as broken_client:
        broken = broken_client.get(f"/context/mcp/{server_id}/tools", headers=pat)
        assert broken.status_code == 502
        assert "invalid response" in broken.json()["detail"]

    def wrong_id_transport(url: str, payload: dict, headers: dict) -> McpHttpResponse:
        if payload.get("method") == "initialize":
            return McpHttpResponse(
                200,
                {"content-type": "application/json"},
                json.dumps({"jsonrpc": "2.0", "id": payload["id"], "result": {"protocolVersion": "x"}}),
            )
        return McpHttpResponse(
            200,
            {"content-type": "application/json"},
            json.dumps({"jsonrpc": "2.0", "id": 999, "result": {"tools": []}}),
        )

    with TestClient(create_app(config, mcp_transport=wrong_id_transport)) as wrong_client:
        wrong = wrong_client.get(f"/context/mcp/{server_id}/tools", headers=pat)
        assert wrong.status_code == 502 and "invalid response" in wrong.json()["detail"]


def test_mcp_proxy_credential_error_is_503(
    config: ControlPlaneConfig, database: Database
) -> None:
    fake = FakeMcpServer()
    seeded = _seed(database)
    pat = _auth(seeded["pat"])
    with TestClient(create_app(config, mcp_transport=fake.transport)) as client:
        server_id = _create_server(
            client, seeded["tokens"]["admin"], name="broken-secret", proxy_mode="read_only"
        )
        # a secret flag without decryptable ciphertext is refused before any network call
        with database.connect() as conn, conn:
            conn.execute(
                "UPDATE mcp_servers SET secret_ciphertext = 'garbage' WHERE id = ?", (server_id,)
            )
        response = client.get(f"/context/mcp/{server_id}/tools", headers=pat)
        assert response.status_code == 503
        assert fake.requests == []
        with database.connect() as conn, conn:
            conn.execute(
                "UPDATE mcp_servers SET secret_ciphertext = NULL WHERE id = ?", (server_id,)
            )
        assert client.get(f"/context/mcp/{server_id}/tools", headers=pat).status_code == 200
        assert fake.requests
        assert all("Authorization" not in entry["headers"] for entry in fake.requests)
