"""Gateway routes for the read-only MCP proxy (V1.1 B5).

Callers authenticate like every gateway route (dashboard session or PAT with
``agent.use``) and only reach servers that are active and visible to their
roles — an invisible, disabled or foreign server is 404 like an absent one.

* ``GET /context/mcp/{server_id}/tools`` — the server's read-only tools
  (``{"server_id","server_name","proxy_mode","read_only_only":true,"count",
  "hidden_tools","tools":[{"name","description","input_schema","read_only"}]}``).
* ``POST /context/mcp/{server_id}/call`` — ``{"tool","arguments"}``: re-lists
  tools upstream, refuses unknown tools (404) and non-read-only tools (403),
  forwards ``tools/call`` and returns ``{"server_id","server_name","tool",
  "is_error","result"}``. Audited as ``mcp.tool_call`` with the tool name and
  argument size only — never argument values; bumps ``use_count``/``last_used_at``.

Both routes answer 409 for a server that cannot be proxied: ``proxy_mode`` not
``read_only`` or transport not ``http`` (directory-only servers). Upstream
transport/JSON-RPC failures are 502; a missing/unreadable credential is 503.
"""

from __future__ import annotations

import json

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from .audit import record_event
from .config import ControlPlaneConfig
from .context_catalog import (
    McpServer,
    get_mcp_server,
    mcp_server_secret_ciphertext,
    record_mcp_server_use,
)
from .credentials import CredentialCipher
from .database import Database
from .http_common import gateway_actor
from .mcp_proxy import (
    McpProxyClient,
    McpProxyError,
    McpTransport,
    classify_tool,
    normalize_tools,
    urllib_mcp_transport,
    validate_tool_call,
)
from .model_catalog import user_role_ids
from .resource_grants import can_access


class McpCallRequest(BaseModel):
    tool: str
    arguments: dict | None = None


def _decrypt_secret(
    conn, settings: ControlPlaneConfig, *, org_id: str, server: McpServer
) -> str | None:
    if not server.has_secret:
        return None
    ciphertext = mcp_server_secret_ciphertext(conn, org_id, server.id)
    if not ciphertext:
        raise HTTPException(status_code=503, detail="MCP server credential is missing")
    try:
        cipher = CredentialCipher.from_config(settings.credential_encryption_key)
        return cipher.decrypt(ciphertext)
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def register_mcp_proxy_routes(
    application: FastAPI,
    database: Database,
    settings: ControlPlaneConfig,
    *,
    transport: McpTransport | None = None,
) -> None:
    proxy_transport = transport or urllib_mcp_transport

    def _resolve_server(conn, row: tuple, server_id: str) -> McpServer:
        role_ids = user_role_ids(conn, row[1])
        server = get_mcp_server(conn, row[5], server_id)
        if (
            server is None
            or server.status != "active"
            or not can_access(
                conn,
                org_id=row[5],
                resource_type="mcp_server",
                resource_id=server.id,
                user_id=row[1],
                role_ids=role_ids,
                visible_roles=server.visible_roles,
            )
        ):
            raise HTTPException(status_code=404, detail="MCP server not found")
        if server.transport != "http":
            raise HTTPException(
                status_code=409,
                detail=(
                    f"MCP server transport {server.transport} is not proxied; "
                    "only http transport can be proxied by the control plane"
                ),
            )
        if server.proxy_mode != "read_only":
            raise HTTPException(
                status_code=409,
                detail="MCP server proxy is not enabled (proxy_mode must be read_only)",
            )
        return server

    def _client(conn, row: tuple, server: McpServer) -> McpProxyClient:
        secret = _decrypt_secret(conn, settings, org_id=row[5], server=server)
        return McpProxyClient(proxy_transport, url=server.endpoint, secret=secret)

    @application.get("/context/mcp/{server_id}/tools")
    def mcp_proxy_tools(
        server_id: str, authorization: str | None = Header(default=None)
    ) -> dict:
        with database.connect() as conn, conn:
            row = gateway_actor(conn, authorization)
            server = _resolve_server(conn, row, server_id)
            client = _client(conn, row, server)
            try:
                result = client.request("tools/list", {})
                tools, hidden = normalize_tools(result, server.read_only_tools)
            except McpProxyError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            return {
                "server_id": server.id,
                "server_name": server.name,
                "proxy_mode": server.proxy_mode,
                "read_only_only": True,
                "count": len(tools),
                "hidden_tools": hidden,
                "tools": tools,
            }

    @application.post("/context/mcp/{server_id}/call")
    def mcp_proxy_call(
        server_id: str,
        body: McpCallRequest,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            row = gateway_actor(conn, authorization)
            server = _resolve_server(conn, row, server_id)
            try:
                tool, arguments = validate_tool_call(body.tool, body.arguments)
            except McpProxyError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            client = _client(conn, row, server)
            try:
                listing = client.request("tools/list", {})
                exists, read_only = classify_tool(
                    listing, tool=tool, allow_list=server.read_only_tools
                )
                if not exists:
                    raise HTTPException(
                        status_code=404, detail=f"tool not found on MCP server: {tool}"
                    )
                if not read_only:
                    raise HTTPException(
                        status_code=403,
                        detail=(
                            f"tool {tool} is not read-only and cannot be forwarded "
                            "(read-only proxy policy)"
                        ),
                    )
                result = client.request("tools/call", {"name": tool, "arguments": arguments})
            except McpProxyError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            is_error = result.get("isError") is True
            record_mcp_server_use(conn, server.id)
            record_event(
                conn,
                action="mcp.tool_call",
                actor_id=row[1],
                org_id=row[5],
                target=server.id,
                detail={
                    "server": server.name,
                    "tool": tool,
                    "arguments_bytes": len(
                        json.dumps(arguments, ensure_ascii=False).encode("utf-8")
                    ),
                    "is_error": is_error,
                },
            )
            return {
                "server_id": server.id,
                "server_name": server.name,
                "tool": tool,
                "is_error": is_error,
                "result": result,
            }


__all__ = ["register_mcp_proxy_routes"]
