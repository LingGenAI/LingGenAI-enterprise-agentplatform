"""Read-only MCP proxy: JSON-RPC over HTTP for org MCP tool servers (V1.1 B5).

The control plane fronts an org's ``http`` MCP server so personal agents reach
tools through the gateway (session or PAT with ``agent.use``) instead of holding
the upstream credential or a direct network path themselves:

* Only servers with ``transport = 'http'`` (MCP Streamable HTTP) and
  ``proxy_mode = 'read_only'`` are proxied; ``stdio``/``sse`` servers and
  ``proxy_mode = 'off'`` stay directory-only (``GET /context/tools``).
* **Read-only policy**: ``tools/list`` forwards only tools whose upstream
  annotation ``readOnlyHint`` is ``true``, plus names in the admin allow-list
  ``read_only_tools`` (for servers that omit annotations). A tool annotated
  ``readOnlyHint: false`` is never forwarded, allow-list or not — fail closed.
* A ``tools/call`` re-fetches ``tools/list`` on every call (no cache): the tool
  must exist and be read-only, so a tool that turns write-capable stops being
  callable immediately.

Wire protocol: JSON-RPC 2.0 messages POSTed to the endpoint with
``Accept: application/json, text/event-stream``. If the ``initialize`` response
carries an ``Mcp-Session-Id`` header the proxy sends ``notifications/initialized``
and repeats the session header on every later request; without one the server is
treated as stateless. Response bodies may be plain JSON or SSE (``data:`` lines)
— both are parsed by ``parse_rpc_response``. Any transport failure, JSON-RPC
error or malformed body becomes ``McpProxyError`` (HTTP 502 at the API).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from urllib.error import HTTPError
from urllib.request import Request, urlopen

PROTOCOL_VERSION = "2025-03-26"
MAX_TOOL_NAME_CHARS = 128
MAX_ARGUMENTS_BYTES = 65536
TOOL_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_.\-]{1,128}$")
_UPSTREAM_TIMEOUT_SECONDS = 30
_ERROR_TEXT_CHARS = 300


class McpProxyError(Exception):
    """Proxy failure carrying the HTTP status the API should answer with."""

    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class McpHttpResponse:
    status: int
    headers: dict[str, str]
    body: str


McpTransport = Callable[[str, dict, dict[str, str]], McpHttpResponse]


def urllib_mcp_transport(url: str, payload: dict, headers: dict[str, str]) -> McpHttpResponse:
    """Default transport: POST JSON and return status/headers/body as-is.

    HTTP error statuses are returned (not raised) so a JSON-RPC error body sent
    with 4xx/5xx reaches the parser; connection-level failures raise OSError.
    """

    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urlopen(request, timeout=_UPSTREAM_TIMEOUT_SECONDS) as response:
            body = response.read().decode("utf-8", "replace")
            return McpHttpResponse(
                status=response.status,
                headers={key.lower(): value for key, value in response.headers.items()},
                body=body,
            )
    except HTTPError as exc:
        body = exc.read().decode("utf-8", "replace") if exc.fp is not None else ""
        raw_headers = exc.headers.items() if exc.headers is not None else []
        return McpHttpResponse(
            status=exc.code,
            headers={key.lower(): value for key, value in raw_headers},
            body=body,
        )


def _header(response: McpHttpResponse, name: str) -> str | None:
    for key, value in response.headers.items():
        if key.lower() == name:
            return value
    return None


def _parse_messages(response: McpHttpResponse) -> list[object]:
    content_type = _header(response, "content-type") or ""
    text = response.body or ""
    if "text/event-stream" in content_type.lower():
        messages: list[object] = []
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped.startswith("data:"):
                continue
            data = stripped[len("data:") :].strip()
            if not data or data == "[DONE]":
                continue
            try:
                messages.append(json.loads(data))
            except json.JSONDecodeError:
                continue
        return messages
    if not text.strip():
        return []
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise McpProxyError("MCP server returned an invalid response") from exc
    if isinstance(parsed, list):
        return list(parsed)
    return [parsed]


def parse_rpc_response(response: McpHttpResponse, request_id: int) -> dict:
    """Return the JSON-RPC ``result`` object (or ``{}``) for ``request_id``."""

    for message in _parse_messages(response):
        if not isinstance(message, dict) or message.get("id") != request_id:
            continue
        error = message.get("error")
        if isinstance(error, dict):
            detail = str(error.get("message") or "unknown error")[:_ERROR_TEXT_CHARS]
            raise McpProxyError(f"MCP server error: {detail}")
        result = message.get("result")
        if result is None:
            return {}
        if isinstance(result, dict):
            return result
        raise McpProxyError("MCP server returned an invalid response")
    raise McpProxyError("MCP server returned an invalid response")


class McpProxyClient:
    """Minimal MCP JSON-RPC client (initialize handshake + one request per call)."""

    def __init__(self, transport: McpTransport, *, url: str, secret: str | None = None) -> None:
        self._transport = transport
        self._url = url
        self._headers: dict[str, str] = {
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
        }
        if secret:
            self._headers["Authorization"] = f"Bearer {secret}"
        self._next_id = 1
        self._initialized = False

    def _send(self, payload: dict) -> McpHttpResponse:
        try:
            return self._transport(self._url, payload, dict(self._headers))
        except (OSError, ValueError) as exc:
            raise McpProxyError("MCP server endpoint failed") from exc

    def initialize(self) -> None:
        if self._initialized:
            return
        request_id = self._next_id
        self._next_id += 1
        response = self._send(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "linggen-control-plane", "version": "1.1"},
                },
            }
        )
        parse_rpc_response(response, request_id)
        session_id = _header(response, "mcp-session-id")
        if session_id:
            self._headers["Mcp-Session-Id"] = session_id
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._initialized = True

    def request(self, method: str, params: dict) -> dict:
        self.initialize()
        request_id = self._next_id
        self._next_id += 1
        response = self._send(
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        )
        return parse_rpc_response(response, request_id)


# --- read-only policy + payload validation ------------------------------------


def is_read_only_tool(tool: dict, allow_list: Sequence[str]) -> bool:
    """``readOnlyHint: true`` or an explicit allow-list entry; ``false`` always denied."""

    name = tool.get("name")
    if not isinstance(name, str) or not TOOL_NAME_PATTERN.match(name):
        return False
    annotations = tool.get("annotations")
    hint = annotations.get("readOnlyHint") if isinstance(annotations, dict) else None
    if hint is True:
        return True
    if hint is False:
        return False
    return name in allow_list


def normalize_tools(result: dict, allow_list: Sequence[str]) -> tuple[list[dict], int]:
    """Read-only tools of an upstream ``tools/list`` result + count of hidden tools."""

    tools = result.get("tools")
    if not isinstance(tools, list):
        raise McpProxyError("MCP server returned an invalid tools/list response")
    allowed: list[dict] = []
    hidden = 0
    seen: set[str] = set()
    for tool in tools:
        if not isinstance(tool, dict):
            hidden += 1
            continue
        name = tool.get("name")
        if not isinstance(name, str) or name in seen:
            hidden += 1
            continue
        seen.add(name)
        if not is_read_only_tool(tool, allow_list):
            hidden += 1
            continue
        schema = tool.get("inputSchema")
        description = tool.get("description")
        allowed.append(
            {
                "name": name,
                "description": description if isinstance(description, str) else "",
                "input_schema": schema if isinstance(schema, dict) else {},
                "read_only": True,
            }
        )
    return allowed, hidden


def classify_tool(result: dict, *, tool: str, allow_list: Sequence[str]) -> tuple[bool, bool]:
    """``(exists, read_only)`` for ``tool`` in an upstream ``tools/list`` result."""

    tools = result.get("tools")
    if not isinstance(tools, list):
        raise McpProxyError("MCP server returned an invalid tools/list response")
    for item in tools:
        if isinstance(item, dict) and item.get("name") == tool:
            return True, is_read_only_tool(item, allow_list)
    return False, False


def validate_tool_call(tool: object, arguments: object) -> tuple[str, dict]:
    """Validate a patch-through ``tools/call`` request; returns ``(name, args)``."""

    name = tool.strip() if isinstance(tool, str) else ""
    if not name or len(name) > MAX_TOOL_NAME_CHARS or not TOOL_NAME_PATTERN.match(name):
        raise McpProxyError("tool must be a valid tool name", status_code=400)
    if arguments is None:
        args: dict = {}
    elif isinstance(arguments, dict):
        args = arguments
    else:
        raise McpProxyError("arguments must be a JSON object", status_code=400)
    size = len(json.dumps(args, ensure_ascii=False).encode("utf-8"))
    if size > MAX_ARGUMENTS_BYTES:
        raise McpProxyError(
            f"arguments must be at most {MAX_ARGUMENTS_BYTES} bytes", status_code=400
        )
    return name, args


__all__ = [
    "MAX_ARGUMENTS_BYTES",
    "MAX_TOOL_NAME_CHARS",
    "PROTOCOL_VERSION",
    "McpHttpResponse",
    "McpProxyClient",
    "McpProxyError",
    "McpTransport",
    "classify_tool",
    "is_read_only_tool",
    "normalize_tools",
    "parse_rpc_response",
    "urllib_mcp_transport",
    "validate_tool_call",
]
