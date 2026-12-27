"""Enterprise context catalog: knowledge sources and MCP tool servers (V1.1 B9/B5).

A ``context_source`` registers an external retrieval endpoint (RAGFlow, Dify or a
plain JSON HTTP endpoint) that the control plane fronts for personal agents:
agents list the sources visible to them (``GET /context/sources``) and retrieve
through the control-plane proxy (``POST /context/sources/{id}/retrieve``), so the
upstream credential stays server-side and every retrieval is audited.

An ``mcp_server`` row is the org's MCP tool directory entry (B5): transport,
endpoint and description, gated by the same role visibility, so an agent can
discover which MCP servers it may connect to (``GET /context/tools``). With
``proxy_mode = 'read_only'`` the control plane also proxies JSON-RPC over HTTP
for that server (``mcp_proxy`` / ``mcp_proxy_api``): an optional upstream
credential (Fernet-encrypted, Bearer injected server-side) and the admin
allow-list ``read_only_tools`` for tools the upstream does not annotate with
``readOnlyHint``. The default ``off`` keeps the server directory-only.

Visibility mirrors the model catalog: an empty ``visible_roles`` list means the
whole organization; otherwise one of the caller's role ids must match. Roles are
resolved to canonical ids at write time (``model_catalog.resolve_role_ids``) and
stored comma-separated. All write helpers run on the caller's connection and do
not commit.
"""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from .model_catalog import resolve_role_ids

SOURCE_KINDS = ("ragflow", "dify", "http", "builtin")
MCP_TRANSPORTS = ("stdio", "sse", "http")
MCP_PROXY_MODES = ("off", "read_only")
STATUSES = ("active", "disabled")
_MAX_OPTIONS_CHARS = 4096
_MAX_READ_ONLY_TOOLS = 100
_TOOL_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_.\-]{1,128}$")

_SOURCE_COLUMNS = (
    "id, org_id, name, kind, endpoint_url, key_hint, secret_ciphertext IS NOT NULL, "
    "options, visible_roles, status, use_count, last_used_at, created_at, updated_at"
)
_MCP_COLUMNS = (
    "id, org_id, name, transport, endpoint, description, visible_roles, status, "
    "proxy_mode, key_hint, secret_ciphertext IS NOT NULL, read_only_tools, "
    "use_count, last_used_at, created_at, updated_at"
)


@dataclass(frozen=True, slots=True)
class ContextSource:
    id: str
    org_id: str
    name: str
    kind: str
    endpoint_url: str
    key_hint: str
    has_secret: bool
    options: str
    visible_roles: tuple[str, ...]
    status: str
    use_count: int
    last_used_at: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class McpServer:
    id: str
    org_id: str
    name: str
    transport: str
    endpoint: str
    description: str
    visible_roles: tuple[str, ...]
    status: str
    proxy_mode: str
    key_hint: str
    has_secret: bool
    read_only_tools: tuple[str, ...]
    use_count: int
    last_used_at: str | None
    created_at: str
    updated_at: str


def _parse_roles(raw: str) -> tuple[str, ...]:
    return tuple(part for part in (raw or "").split(",") if part)


def _resolve_roles(conn: sqlite3.Connection, org_id: str, roles: Sequence[str]) -> str:
    if not roles:
        return ""
    return ",".join(resolve_role_ids(conn, org_id, roles))


def is_visible(visible_roles: tuple[str, ...], role_ids: set[str]) -> bool:
    """Empty allow-list = whole organization; otherwise one role id must match."""

    return not visible_roles or bool(set(visible_roles) & role_ids)


def _validate_name(name: str) -> str:
    clean = name.strip()
    if not clean or len(clean) > 80:
        raise ValueError("name must be 1-80 characters")
    return clean


def _validate_kind(kind: str) -> str:
    clean = kind.strip()
    if clean not in SOURCE_KINDS:
        raise ValueError(f"kind must be one of {', '.join(SOURCE_KINDS)}")
    return clean


def _validate_endpoint_url(url: str) -> str:
    clean = url.strip()
    if not clean.startswith(("http://", "https://")):
        raise ValueError("endpoint_url must start with http:// or https://")
    return clean


def _validate_options(kind: str, options: dict | None) -> str:
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise ValueError("options must be a JSON object")
    if kind == "ragflow":
        dataset_ids = options.get("dataset_ids")
        if (
            not isinstance(dataset_ids, list)
            or not dataset_ids
            or not all(isinstance(item, str) and item.strip() for item in dataset_ids)
        ):
            raise ValueError(
                "ragflow sources require options.dataset_ids as a non-empty list of dataset ids"
            )
    text = json.dumps(options, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if len(text) > _MAX_OPTIONS_CHARS:
        raise ValueError(f"options must be at most {_MAX_OPTIONS_CHARS} characters")
    return text


def _validate_transport(transport: str) -> str:
    clean = transport.strip()
    if clean not in MCP_TRANSPORTS:
        raise ValueError(f"transport must be one of {', '.join(MCP_TRANSPORTS)}")
    return clean


def _validate_mcp_endpoint(transport: str, endpoint: str) -> str:
    clean = endpoint.strip()
    if not clean:
        raise ValueError("endpoint is required")
    if transport != "stdio" and not clean.startswith(("http://", "https://")):
        raise ValueError("endpoint must start with http:// or https:// for sse/http transports")
    return clean


def _source_from_row(row: tuple) -> ContextSource:
    (
        id_, org_id, name, kind, endpoint_url, key_hint, has_secret,
        options, visible_roles, status, use_count, last_used_at, created_at, updated_at,
    ) = row
    return ContextSource(
        id=id_,
        org_id=org_id,
        name=name,
        kind=kind,
        endpoint_url=endpoint_url,
        key_hint=key_hint,
        has_secret=bool(has_secret),
        options=options,
        visible_roles=_parse_roles(visible_roles),
        status=status,
        use_count=use_count,
        last_used_at=last_used_at,
        created_at=created_at,
        updated_at=updated_at,
    )


def _mcp_from_row(row: tuple) -> McpServer:
    (
        id_, org_id, name, transport, endpoint, description, visible_roles, status,
        proxy_mode, key_hint, has_secret, read_only_tools, use_count, last_used_at,
        created_at, updated_at,
    ) = row
    return McpServer(
        id=id_,
        org_id=org_id,
        name=name,
        transport=transport,
        endpoint=endpoint,
        description=description,
        visible_roles=_parse_roles(visible_roles),
        status=status,
        proxy_mode=proxy_mode,
        key_hint=key_hint,
        has_secret=bool(has_secret),
        read_only_tools=_parse_tool_list(read_only_tools),
        use_count=use_count,
        last_used_at=last_used_at,
        created_at=created_at,
        updated_at=updated_at,
    )


def _parse_tool_list(raw: str) -> tuple[str, ...]:
    try:
        items = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return ()
    if not isinstance(items, list):
        return ()
    return tuple(item for item in items if isinstance(item, str) and _TOOL_NAME_PATTERN.match(item))


def _validate_proxy_mode(mode: str) -> str:
    clean = (mode or "").strip()
    if clean not in MCP_PROXY_MODES:
        raise ValueError(f"proxy_mode must be one of {', '.join(MCP_PROXY_MODES)}")
    return clean


def _validate_read_only_tools(tools: Sequence[str]) -> str:
    if isinstance(tools, str) or not isinstance(tools, (list, tuple)):
        raise ValueError("read_only_tools must be a list of tool names")
    clean: list[str] = []
    for tool in tools:
        if not isinstance(tool, str) or not _TOOL_NAME_PATTERN.match(tool.strip()):
            raise ValueError(f"invalid tool name: {tool!r}")
        name = tool.strip()
        if name not in clean:
            clean.append(name)
    if len(clean) > _MAX_READ_ONLY_TOOLS:
        raise ValueError(f"read_only_tools must list at most {_MAX_READ_ONLY_TOOLS} tools")
    return json.dumps(clean, ensure_ascii=False, separators=(",", ":"))


# --- Context sources (knowledge sources, B9) --------------------------------


def create_source(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    name: str,
    kind: str,
    endpoint_url: str,
    options: dict | None = None,
    visible_roles: Sequence[str] = (),
    created_by: str | None = None,
) -> str:
    """Register one context source; returns its id. Secrets are set separately."""

    clean_name = _validate_name(name)
    clean_kind = _validate_kind(kind)
    clean_url = "" if clean_kind == "builtin" else _validate_endpoint_url(endpoint_url)
    options_text = _validate_options(clean_kind, options)
    roles_text = _resolve_roles(conn, org_id, visible_roles)
    source_id = f"src_{uuid.uuid4().hex}"
    try:
        conn.execute(
            """
            INSERT INTO context_sources
                (id, org_id, name, kind, endpoint_url, options, visible_roles, created_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (source_id, org_id, clean_name, clean_kind, clean_url, options_text, roles_text, created_by),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"context source name already exists in this organization: {clean_name}") from exc
    return source_id


def get_source(conn: sqlite3.Connection, org_id: str, source_id: str) -> ContextSource | None:
    row = conn.execute(
        f"SELECT {_SOURCE_COLUMNS} FROM context_sources WHERE org_id = ? AND id = ?",
        (org_id, source_id),
    ).fetchone()
    return None if row is None else _source_from_row(row)


def list_sources(conn: sqlite3.Connection, org_id: str) -> list[ContextSource]:
    rows = conn.execute(
        f"SELECT {_SOURCE_COLUMNS} FROM context_sources WHERE org_id = ? ORDER BY name",
        (org_id,),
    ).fetchall()
    return [_source_from_row(row) for row in rows]


def visible_sources(
    conn: sqlite3.Connection, org_id: str, role_ids: set[str]
) -> list[ContextSource]:
    """Active sources of the org that the caller's roles may see."""

    return [
        source
        for source in list_sources(conn, org_id)
        if source.status == "active" and is_visible(source.visible_roles, role_ids)
    ]


def update_source(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    source_id: str,
    name: str | None = None,
    kind: str | None = None,
    endpoint_url: str | None = None,
    options: dict | None = None,
    visible_roles: Sequence[str] | None = None,
) -> bool:
    """Change metadata/visibility of an org's source; False when absent."""

    current = get_source(conn, org_id, source_id)
    if current is None:
        return False
    updates: list[str] = []
    params: list[object] = []
    if name is not None:
        updates.append("name = ?")
        params.append(_validate_name(name))
    new_kind = current.kind
    if kind is not None:
        new_kind = _validate_kind(kind)
        updates.append("kind = ?")
        params.append(new_kind)
    if new_kind == "builtin":
        if endpoint_url is not None and endpoint_url.strip():
            raise ValueError("builtin sources do not use endpoint_url")
        if kind is not None and current.kind != "builtin":
            updates.append("endpoint_url = ?")
            params.append("")
    elif endpoint_url is not None:
        updates.append("endpoint_url = ?")
        params.append(_validate_endpoint_url(endpoint_url))
    if (
        new_kind != "builtin"
        and not any(item.startswith("endpoint_url") for item in updates)
        and not (current.endpoint_url or "").strip()
    ):
        raise ValueError("endpoint_url is required when switching away from a builtin source")
    if options is not None or kind is not None:
        raw_options = options if options is not None else json.loads(current.options)
        updates.append("options = ?")
        params.append(_validate_options(new_kind, raw_options))
    if visible_roles is not None:
        updates.append("visible_roles = ?")
        params.append(_resolve_roles(conn, org_id, visible_roles))
    if not updates:
        return True
    updates.append("updated_at = CURRENT_TIMESTAMP")
    params.extend([source_id, org_id])
    try:
        cursor = conn.execute(
            f"UPDATE context_sources SET {', '.join(updates)} WHERE id = ? AND org_id = ?",
            params,
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("context source name already exists in this organization") from exc
    return cursor.rowcount > 0


def set_source_secret(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    source_id: str,
    cipher,
    secret: str | None,
) -> bool:
    """Set (Fernet-encrypt) or clear the upstream credential of an org's source."""

    if secret:
        ciphertext: str | None = cipher.encrypt(secret)
        hint = secret[-4:]
    else:
        ciphertext, hint = None, ""
    cursor = conn.execute(
        """
        UPDATE context_sources
        SET secret_ciphertext = ?, key_hint = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND org_id = ?
        """,
        (ciphertext, hint, source_id, org_id),
    )
    return cursor.rowcount > 0


def set_source_status(
    conn: sqlite3.Connection, *, org_id: str, source_id: str, status: str
) -> bool:
    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    cursor = conn.execute(
        """
        UPDATE context_sources SET status = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND org_id = ?
        """,
        (status, source_id, org_id),
    )
    return cursor.rowcount > 0


def record_source_use(
    conn: sqlite3.Connection, source_id: str, *, now: datetime | None = None
) -> None:
    conn.execute(
        "UPDATE context_sources SET use_count = use_count + 1, last_used_at = ? WHERE id = ?",
        ((now or datetime.now(UTC)).isoformat(), source_id),
    )


def source_secret_ciphertext(
    conn: sqlite3.Connection, org_id: str, source_id: str
) -> str | None:
    """Encrypted upstream credential of an org's source (never leaves the server)."""

    row = conn.execute(
        "SELECT secret_ciphertext FROM context_sources WHERE org_id = ? AND id = ?",
        (org_id, source_id),
    ).fetchone()
    return None if row is None else row[0]


# --- MCP tool directory (B5 lightweight) ------------------------------------


def create_mcp_server(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    name: str,
    transport: str,
    endpoint: str,
    description: str = "",
    visible_roles: Sequence[str] = (),
    proxy_mode: str = "off",
    read_only_tools: Sequence[str] = (),
    created_by: str | None = None,
) -> str:
    clean_name = _validate_name(name)
    clean_transport = _validate_transport(transport)
    clean_endpoint = _validate_mcp_endpoint(clean_transport, endpoint)
    clean_proxy_mode = _validate_proxy_mode(proxy_mode)
    tools_text = _validate_read_only_tools(list(read_only_tools))
    if clean_proxy_mode == "read_only" and clean_transport != "http":
        raise ValueError("proxy_mode=read_only requires transport=http")
    roles_text = _resolve_roles(conn, org_id, visible_roles)
    server_id = f"mcp_{uuid.uuid4().hex}"
    try:
        conn.execute(
            """
            INSERT INTO mcp_servers (
                id, org_id, name, transport, endpoint, description, visible_roles,
                proxy_mode, read_only_tools, created_by
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                server_id,
                org_id,
                clean_name,
                clean_transport,
                clean_endpoint,
                description.strip(),
                roles_text,
                clean_proxy_mode,
                tools_text,
                created_by,
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"MCP server name already exists in this organization: {clean_name}") from exc
    return server_id


def get_mcp_server(conn: sqlite3.Connection, org_id: str, server_id: str) -> McpServer | None:
    row = conn.execute(
        f"SELECT {_MCP_COLUMNS} FROM mcp_servers WHERE org_id = ? AND id = ?",
        (org_id, server_id),
    ).fetchone()
    return None if row is None else _mcp_from_row(row)


def list_mcp_servers(conn: sqlite3.Connection, org_id: str) -> list[McpServer]:
    rows = conn.execute(
        f"SELECT {_MCP_COLUMNS} FROM mcp_servers WHERE org_id = ? ORDER BY name",
        (org_id,),
    ).fetchall()
    return [_mcp_from_row(row) for row in rows]


def visible_mcp_servers(
    conn: sqlite3.Connection, org_id: str, role_ids: set[str]
) -> list[McpServer]:
    return [
        server
        for server in list_mcp_servers(conn, org_id)
        if server.status == "active" and is_visible(server.visible_roles, role_ids)
    ]


def update_mcp_server(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    server_id: str,
    name: str | None = None,
    transport: str | None = None,
    endpoint: str | None = None,
    description: str | None = None,
    visible_roles: Sequence[str] | None = None,
    proxy_mode: str | None = None,
    read_only_tools: Sequence[str] | None = None,
) -> bool:
    current = get_mcp_server(conn, org_id, server_id)
    if current is None:
        return False
    updates: list[str] = []
    params: list[object] = []
    if name is not None:
        updates.append("name = ?")
        params.append(_validate_name(name))
    new_transport = current.transport
    if transport is not None:
        new_transport = _validate_transport(transport)
        updates.append("transport = ?")
        params.append(new_transport)
    new_proxy_mode = current.proxy_mode
    if proxy_mode is not None:
        new_proxy_mode = _validate_proxy_mode(proxy_mode)
        updates.append("proxy_mode = ?")
        params.append(new_proxy_mode)
    if new_proxy_mode == "read_only" and new_transport != "http":
        raise ValueError("proxy_mode=read_only requires transport=http")
    if read_only_tools is not None:
        updates.append("read_only_tools = ?")
        params.append(_validate_read_only_tools(read_only_tools))
    new_endpoint = current.endpoint
    if endpoint is not None:
        new_endpoint = endpoint
    if endpoint is not None or transport is not None:
        clean_endpoint = _validate_mcp_endpoint(new_transport, new_endpoint)
        if endpoint is not None or clean_endpoint != current.endpoint:
            updates.append("endpoint = ?")
            params.append(clean_endpoint)
    if description is not None:
        updates.append("description = ?")
        params.append(description.strip())
    if visible_roles is not None:
        updates.append("visible_roles = ?")
        params.append(_resolve_roles(conn, org_id, visible_roles))
    if not updates:
        return True
    updates.append("updated_at = CURRENT_TIMESTAMP")
    params.extend([server_id, org_id])
    try:
        cursor = conn.execute(
            f"UPDATE mcp_servers SET {', '.join(updates)} WHERE id = ? AND org_id = ?",
            params,
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("MCP server name already exists in this organization") from exc
    return cursor.rowcount > 0


def set_mcp_server_secret(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    server_id: str,
    cipher,
    secret: str | None,
) -> bool:
    """Set (Fernet-encrypt) or clear the upstream Bearer credential of an MCP server."""

    if secret:
        ciphertext: str | None = cipher.encrypt(secret)
        hint = secret[-4:]
    else:
        ciphertext, hint = None, ""
    cursor = conn.execute(
        """
        UPDATE mcp_servers
        SET secret_ciphertext = ?, key_hint = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND org_id = ?
        """,
        (ciphertext, hint, server_id, org_id),
    )
    return cursor.rowcount > 0


def mcp_server_secret_ciphertext(
    conn: sqlite3.Connection, org_id: str, server_id: str
) -> str | None:
    """Encrypted upstream credential of an org's MCP server (never leaves the server)."""

    row = conn.execute(
        "SELECT secret_ciphertext FROM mcp_servers WHERE org_id = ? AND id = ?",
        (org_id, server_id),
    ).fetchone()
    return None if row is None else row[0]


def record_mcp_server_use(
    conn: sqlite3.Connection, server_id: str, *, now: datetime | None = None
) -> None:
    conn.execute(
        "UPDATE mcp_servers SET use_count = use_count + 1, last_used_at = ? WHERE id = ?",
        ((now or datetime.now(UTC)).isoformat(), server_id),
    )


def set_mcp_server_status(
    conn: sqlite3.Connection, *, org_id: str, server_id: str, status: str
) -> bool:
    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    cursor = conn.execute(
        """
        UPDATE mcp_servers SET status = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND org_id = ?
        """,
        (status, server_id, org_id),
    )
    return cursor.rowcount > 0


__all__ = [
    "MCP_PROXY_MODES",
    "MCP_TRANSPORTS",
    "SOURCE_KINDS",
    "STATUSES",
    "ContextSource",
    "McpServer",
    "create_mcp_server",
    "create_source",
    "get_mcp_server",
    "get_source",
    "is_visible",
    "list_mcp_servers",
    "list_sources",
    "mcp_server_secret_ciphertext",
    "record_mcp_server_use",
    "record_source_use",
    "set_mcp_server_secret",
    "set_mcp_server_status",
    "set_source_secret",
    "set_source_status",
    "source_secret_ciphertext",
    "update_mcp_server",
    "update_source",
    "visible_mcp_servers",
    "visible_sources",
]
