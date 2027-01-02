"""Platform MCP Server endpoint: expose LingGen capabilities to MCP clients (V1.1 B7).

External MCP clients (Claude Desktop, IDEs, agent frameworks) POST JSON-RPC 2.0
messages to ``POST /mcp`` (stateless: no ``Mcp-Session-Id``, no GET SSE stream —
``GET /mcp`` answers 405). Authentication is a gateway bearer (dashboard session,
PAT or service token) holding ``agent.use``; every call runs with the caller's
identity, so role-based visibility matches the gateway routes exactly.

Methods: ``initialize``, ``notifications/initialized`` (→ 202), ``ping``,
``tools/list``, ``tools/call``. Unknown methods → -32601, malformed envelopes →
-32600/-32700, unknown tool → -32602. Tool-level failures come back as a normal
result with ``isError: true`` (JSON-RPC errors are reserved for protocol faults).

Exposed tools:

- ``list_models`` — models visible to the caller (``GET /v1/models`` equivalent).
- ``list_context_sources`` — active visible knowledge sources.
- ``retrieve_context`` — ``{source_id, query, top_k?}`` retrieval through the
  control-plane proxy (upstream credential injected server-side, audited as
  ``context.retrieve`` with ``via: mcp_endpoint``, no query text).
- ``get_my_preset`` — the caller's effective Agent preset (``GET /me/preset``).
- ``list_my_skills`` — the caller's effective skill packages (``GET /me/skills``).

Every ``tools/call`` is audited as ``mcp_endpoint.call`` (tool name + is_error).
"""

from __future__ import annotations

import json

from fastapi import FastAPI, Header, Request, Response
from fastapi.responses import JSONResponse

from .audit import record_event
from .config import VERSION, ControlPlaneConfig
from .context_catalog import (
    get_mcp_server,
    get_source,
    list_sources,
    record_source_use,
    source_secret_ciphertext,
)
from .context_proxy import (
    build_retrieve_request,
    normalize_retrieve_response,
    validate_query,
    validate_top_k,
)
from .credentials import CredentialCipher
from .database import Database
from .embeddings import semantic_query
from .http_common import gateway_actor
from .knowledge_base import retrieve_builtin
from .model_catalog import is_visible_to, list_active_models, user_role_ids
from .model_gateway import SyncTransport, urllib_transport
from .presets import resolve_effective_preset
from .resource_grants import can_access, has_grant
from .skills import resolve_effective_skills

PROTOCOL_VERSION = "2025-03-26"
SERVER_NAME = "linggen-enterprise"

MCP_TOOLS: list[dict] = [
    {
        "name": "list_models",
        "description": "列出当前调用方可用的企业模型（等价 GET /v1/models）",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_context_sources",
        "description": "列出对当前调用方可见的已启用知识源（等价 GET /context/sources）",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "retrieve_context",
        "description": "经控制面代理检索知识源（等价 POST /context/sources/{id}/retrieve）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_id": {"type": "string", "description": "list_context_sources 返回的知识源 id"},
                "query": {"type": "string", "maxLength": 4000},
                "top_k": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
            },
            "required": ["source_id", "query"],
        },
    },
    {
        "name": "get_my_preset",
        "description": "读取当前调用方生效的 Agent 预设（等价 GET /me/preset）",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_my_skills",
        "description": "列出当前调用方生效的技能包（等价 GET /me/skills）",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


class ToolError(Exception):
    """Expected tool-level failure reported as a result with ``isError: true``."""


def _no_arguments(tool: str, arguments: dict) -> None:
    if arguments:
        raise ToolError(f"{tool} takes no arguments")


def _rpc_error(request_id: object, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _preset_payload(effective, conn=None, row: tuple | None = None) -> dict:
    if effective is None:
        return {"preset": None, "resolved_from": None}
    preset = effective.preset
    resolved_sources: list[dict] = []
    if conn is not None and row is not None:
        role_ids = user_role_ids(conn, row[1])
        for source_id in preset.context_sources:
            source = get_source(conn, row[5], source_id)
            if source is None or source.status != "active":
                continue
            if not can_access(
                conn,
                org_id=row[5],
                resource_type="context_source",
                resource_id=source.id,
                user_id=row[1],
                role_ids=role_ids,
                visible_roles=source.visible_roles,
            ):
                continue
            resolved_sources.append({"id": source.id, "name": source.name, "kind": source.kind})
        resolved_mcp: list[dict] = []
        for server_id in preset.mcp_servers:
            server = get_mcp_server(conn, row[5], server_id)
            if server is None or server.status != "active":
                continue
            if not can_access(
                conn,
                org_id=row[5],
                resource_type="mcp_server",
                resource_id=server.id,
                user_id=row[1],
                role_ids=role_ids,
                visible_roles=server.visible_roles,
            ):
                continue
            resolved_mcp.append(
                {
                    "id": server.id,
                    "name": server.name,
                    "transport": server.transport,
                    "endpoint": server.endpoint,
                    "proxy_mode": server.proxy_mode,
                }
            )
    else:
        resolved_mcp = []
    return {
        "preset": {
            "id": preset.id,
            "name": preset.name,
            "description": preset.description,
            "system_prompt": preset.system_prompt,
            "model": preset.model,
            "skills": list(preset.skills),
            "tools": list(preset.tools),
            "context_sources": list(preset.context_sources),
            "mcp_servers": list(preset.mcp_servers),
            "quota_policy_id": preset.quota_policy_id,
        },
        "resolved_context_sources": resolved_sources,
        "resolved_mcp_servers": resolved_mcp,
        "resolved_from": {
            "target_type": effective.target_type,
            "target_id": effective.target_id,
            "target_label": effective.target_label,
        },
    }


def register_mcp_server_routes(
    application: FastAPI,
    database: Database,
    settings: ControlPlaneConfig,
    *,
    transport: SyncTransport | None = None,
) -> None:
    retrieve_transport = transport or urllib_transport

    def _list_models(conn, row: tuple, arguments: dict) -> dict:
        _no_arguments("list_models", arguments)
        role_ids = user_role_ids(conn, row[1])
        entries = [
            entry
            for entry in list_active_models(conn, row[5])
            if entry.kind == "chat"
            and (
            is_visible_to(entry, role_ids)
            or has_grant(
                conn,
                org_id=row[5],
                resource_type="model",
                resource_id=entry.id,
                user_id=row[1],
            ))
        ]
        return {
            "models": [
                {"id": entry.name, "owned_by": entry.provider, "display_name": entry.display_name}
                for entry in entries
            ]
        }

    def _list_context_sources(conn, row: tuple, arguments: dict) -> dict:
        _no_arguments("list_context_sources", arguments)
        role_ids = user_role_ids(conn, row[1])
        return {
            "sources": [
                {"id": source.id, "name": source.name, "kind": source.kind}
                for source in list_sources(conn, row[5])
                if source.status == "active"
                and can_access(
                    conn,
                    org_id=row[5],
                    resource_type="context_source",
                    resource_id=source.id,
                    user_id=row[1],
                    role_ids=role_ids,
                    visible_roles=source.visible_roles,
                )
            ]
        }

    def _retrieve_context(conn, row: tuple, arguments: dict) -> dict:
        unknown = set(arguments) - {"source_id", "query", "top_k"}
        if unknown:
            raise ToolError(f"unexpected arguments: {', '.join(sorted(unknown))}")
        source_id = arguments.get("source_id")
        if not isinstance(source_id, str) or not source_id.strip():
            raise ToolError("source_id is required")
        raw_query = arguments.get("query")
        try:
            query = validate_query(raw_query if isinstance(raw_query, str) else "")
            top_k = validate_top_k(arguments.get("top_k", 5))
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        role_ids = user_role_ids(conn, row[1])
        source = get_source(conn, row[5], source_id.strip())
        if source is None or source.status != "active" or not can_access(
            conn,
            org_id=row[5],
            resource_type="context_source",
            resource_id=source.id,
            user_id=row[1],
            role_ids=role_ids,
            visible_roles=source.visible_roles,
        ):
            raise ToolError("context source not found")
        if source.kind == "builtin":
            semantic = semantic_query(conn, settings, org_id=row[5], query=query)
            hits, upstream = retrieve_builtin(
                conn,
                org_id=row[5],
                source_id=source.id,
                query=query,
                top_k=top_k,
                semantic_query=semantic.vector,
                semantic_model=semantic.model,
                semantic_error=semantic.error,
            )
        else:
            secret: str | None = None
            if source.has_secret:
                ciphertext = source_secret_ciphertext(conn, row[5], source.id)
                if not ciphertext:
                    raise ToolError("context source credential is missing")
                try:
                    cipher = CredentialCipher.from_config(settings.credential_encryption_key)
                    secret = cipher.decrypt(ciphertext)
                except ValueError as exc:
                    raise ToolError(str(exc)) from exc
            url, payload, headers = build_retrieve_request(
                source.kind, source.endpoint_url, source.options, secret, query, top_k
            )
            try:
                upstream = retrieve_transport(url, payload, headers)
            except (OSError, ValueError) as exc:
                raise ToolError("context source endpoint failed") from exc
            hits = normalize_retrieve_response(source.kind, upstream)
        record_source_use(conn, source.id)
        record_event(
            conn,
            action="context.retrieve",
            actor_id=row[1],
            org_id=row[5],
            target=source.id,
            detail={
                "source": source.name,
                "top_k": top_k,
                "query_chars": len(query),
                "hits": len(hits),
                "via": "mcp_endpoint",
            },
        )
        return {
            "source_id": source.id,
            "source_name": source.name,
            "kind": source.kind,
            "count": len(hits),
            "hits": hits,
            "raw": upstream,
        }

    def _get_my_preset(conn, row: tuple, arguments: dict) -> dict:
        _no_arguments("get_my_preset", arguments)
        return _preset_payload(resolve_effective_preset(conn, row[5], row[1]), conn, row)

    def _list_my_skills(conn, row: tuple, arguments: dict) -> dict:
        _no_arguments("list_my_skills", arguments)
        return {
            "skills": [
                {
                    "name": skill.name,
                    "description": skill.description,
                    "version": skill.version,
                    "sha256": skill.sha256,
                    "size_bytes": skill.size_bytes,
                }
                for skill in resolve_effective_skills(conn, row[5], row[1])
            ]
        }

    runners = {
        "list_models": _list_models,
        "list_context_sources": _list_context_sources,
        "retrieve_context": _retrieve_context,
        "get_my_preset": _get_my_preset,
        "list_my_skills": _list_my_skills,
    }

    @application.post("/mcp", response_model=None)
    async def mcp_endpoint(
        request: Request, authorization: str | None = Header(default=None)
    ) -> Response:
        raw = await request.body()
        try:
            message = json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JSONResponse(status_code=400, content=_rpc_error(None, -32700, "Parse error"))
        if (
            not isinstance(message, dict)
            or message.get("jsonrpc") != "2.0"
            or not isinstance(message.get("method"), str)
        ):
            raw_id = message.get("id") if isinstance(message, dict) else None
            request_id = raw_id if isinstance(raw_id, (str, int)) and not isinstance(raw_id, bool) else None
            return JSONResponse(status_code=200, content=_rpc_error(request_id, -32600, "Invalid Request"))
        method = message["method"]
        if "id" not in message:
            # JSON-RPC notification (e.g. notifications/initialized): authenticate, then 202
            with database.connect() as conn:
                gateway_actor(conn, authorization)
            return Response(status_code=202)
        request_id = message.get("id")
        with database.connect() as conn, conn:
            row = gateway_actor(conn, authorization)
            if method == "initialize":
                result: dict = {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": VERSION},
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": MCP_TOOLS}
            elif method == "tools/call":
                params = message.get("params")
                if not isinstance(params, dict) or not isinstance(params.get("name"), str):
                    return JSONResponse(
                        status_code=200,
                        content=_rpc_error(request_id, -32602, "Invalid params: tool name is required"),
                    )
                tool_name = params["name"]
                runner = runners.get(tool_name)
                if runner is None:
                    return JSONResponse(
                        status_code=200,
                        content=_rpc_error(request_id, -32602, f"Unknown tool: {tool_name}"),
                    )
                arguments = params.get("arguments")
                if arguments is None:
                    arguments = {}
                if not isinstance(arguments, dict):
                    return JSONResponse(
                        status_code=200,
                        content=_rpc_error(request_id, -32602, "Invalid params: arguments must be an object"),
                    )
                try:
                    payload = runner(conn, row, arguments)
                    is_error = False
                except ToolError as exc:
                    payload, is_error = str(exc), True
                record_event(
                    conn,
                    action="mcp_endpoint.call",
                    actor_id=row[1],
                    org_id=row[5],
                    target=tool_name,
                    detail={"tool": tool_name, "is_error": is_error},
                )
                if is_error:
                    result = {"content": [{"type": "text", "text": str(payload)}], "isError": True}
                else:
                    result = {
                        "content": [
                            {"type": "text", "text": json.dumps(payload, ensure_ascii=False)}
                        ],
                        "isError": False,
                        "structuredContent": payload,
                    }
            else:
                return JSONResponse(
                    status_code=200,
                    content=_rpc_error(request_id, -32601, f"Method not found: {method}"),
                )
            return JSONResponse(
                status_code=200,
                content={"jsonrpc": "2.0", "id": request_id, "result": result},
            )


__all__ = ["MCP_TOOLS", "PROTOCOL_VERSION", "SERVER_NAME", "ToolError", "register_mcp_server_routes"]
