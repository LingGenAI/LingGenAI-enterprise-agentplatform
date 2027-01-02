"""Agent preset templates: prompt/skills/tools/model/quota bundles bound to teams or users (V1.1 B2).

An org admin curates *agent presets* — a named bundle of system prompt, default
model alias, skill names, tool names and an optional quota-policy reference —
and assigns each preset to a **team** or a **user**. A target holds at most one
preset (re-assigning replaces the old one), which keeps resolution deterministic.

A user's *effective preset* is resolved at read time:

1. the user's own assignment, when that preset is active; otherwise
2. the nearest team assignment walking up the team tree (team → parent → …),
   skipping disabled presets and guarding against parent cycles.

Because resolution happens on read, a newly provisioned user inherits their
team's preset immediately with no extra provisioning step. ``GET /me/preset``
(session or PAT) and the console use the same resolver, so the desktop runtime
and the API agree on one persona.

Validation is referential, not decorative: ``model`` must exist in the org's
model catalog when set, and ``quota_policy_id`` must reference a quota policy
that belongs to the org when set. All write helpers run on the caller's
connection and do not commit.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

TARGET_TYPES = ("team", "user")
STATUSES = ("active", "disabled")
MAX_SKILLS = 50
MAX_TOOLS = 50
MAX_CONTEXT_SOURCES = 20
MAX_MCP_SERVERS = 20
MAX_ENTRY_CHARS = 64
MAX_SYSTEM_PROMPT_CHARS = 8000
MAX_DESCRIPTION_CHARS = 500
MAX_TREE_DEPTH = 32

_PRESET_COLUMNS = (
    "id, org_id, name, description, system_prompt, model, skills, tools, "
    "quota_policy_id, status, created_at, updated_at, context_sources, mcp_servers"
)


@dataclass(frozen=True, slots=True)
class AgentPreset:
    id: str
    org_id: str
    name: str
    description: str
    system_prompt: str
    model: str
    skills: tuple[str, ...]
    tools: tuple[str, ...]
    context_sources: tuple[str, ...]
    mcp_servers: tuple[str, ...]
    quota_policy_id: str
    status: str
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class PresetAssignment:
    preset_id: str
    target_type: str
    target_id: str
    target_label: str
    assigned_at: str


@dataclass(frozen=True, slots=True)
class EffectivePreset:
    preset: AgentPreset
    target_type: str
    target_id: str
    target_label: str


def _validate_name(name: str) -> str:
    clean = name.strip()
    if not clean or len(clean) > 80:
        raise ValueError("name must be 1-80 characters")
    return clean


def _validate_description(description: str) -> str:
    clean = description.strip()
    if len(clean) > MAX_DESCRIPTION_CHARS:
        raise ValueError(f"description must be at most {MAX_DESCRIPTION_CHARS} characters")
    return clean


def _validate_system_prompt(system_prompt: str) -> str:
    prompt = system_prompt or ""
    if len(prompt) > MAX_SYSTEM_PROMPT_CHARS:
        raise ValueError(f"system_prompt must be at most {MAX_SYSTEM_PROMPT_CHARS} characters")
    return prompt


def _validate_list(items: Sequence[str], field: str, limit: int) -> str:
    cleaned: list[str] = []
    for item in items:
        entry = (item or "").strip()
        if not entry:
            continue
        if len(entry) > MAX_ENTRY_CHARS:
            raise ValueError(f"{field} entries must be at most {MAX_ENTRY_CHARS} characters")
        if entry not in cleaned:
            cleaned.append(entry)
    if len(cleaned) > limit:
        raise ValueError(f"{field} must have at most {limit} entries")
    return json.dumps(cleaned, ensure_ascii=False)


def _validate_context_sources(
    conn: sqlite3.Connection, org_id: str, items: Sequence[str]
) -> str:
    """Dedupe source ids and require each to be a context source of this org."""

    cleaned: list[str] = []
    for item in items:
        entry = (item or "").strip()
        if entry and entry not in cleaned:
            cleaned.append(entry)
    if len(cleaned) > MAX_CONTEXT_SOURCES:
        raise ValueError(f"context_sources must have at most {MAX_CONTEXT_SOURCES} entries")
    for entry in cleaned:
        row = conn.execute(
            "SELECT 1 FROM context_sources WHERE id = ? AND org_id = ?", (entry, org_id)
        ).fetchone()
        if row is None:
            raise ValueError(f"context source not found in this organization: {entry}")
    return json.dumps(cleaned, ensure_ascii=False)


def _validate_mcp_servers(
    conn: sqlite3.Connection, org_id: str, items: Sequence[str]
) -> str:
    """Dedupe MCP server ids and require each to be an MCP server of this org."""

    cleaned: list[str] = []
    for item in items:
        entry = (item or "").strip()
        if entry and entry not in cleaned:
            cleaned.append(entry)
    if len(cleaned) > MAX_MCP_SERVERS:
        raise ValueError(f"mcp_servers must have at most {MAX_MCP_SERVERS} entries")
    for entry in cleaned:
        row = conn.execute(
            "SELECT 1 FROM mcp_servers WHERE id = ? AND org_id = ?", (entry, org_id)
        ).fetchone()
        if row is None:
            raise ValueError(f"mcp server not found in this organization: {entry}")
    return json.dumps(cleaned, ensure_ascii=False)


def _validate_model(conn: sqlite3.Connection, org_id: str, model: str) -> str:
    clean = (model or "").strip()
    if not clean:
        return ""
    row = conn.execute(
        "SELECT 1 FROM models WHERE org_id = ? AND name = ?", (org_id, clean)
    ).fetchone()
    if row is None:
        raise ValueError(f"model is not in this organization's model catalog: {clean}")
    return clean


def _validate_quota_policy(conn: sqlite3.Connection, org_id: str, policy_id: str) -> str:
    clean = (policy_id or "").strip()
    if not clean:
        return ""
    row = conn.execute(
        "SELECT scope, scope_id FROM quota_policies WHERE id = ?", (clean,)
    ).fetchone()
    if row is None:
        raise ValueError(f"quota policy not found: {clean}")
    scope, scope_id = row
    if scope == "org":
        in_org = scope_id == org_id
    elif scope == "user":
        in_org = (
            conn.execute(
                "SELECT 1 FROM users WHERE id = ? AND org_id = ?", (scope_id, org_id)
            ).fetchone()
            is not None
        )
    else:  # role: org-owned roles plus shared builtin roles
        in_org = (
            conn.execute(
                "SELECT 1 FROM roles WHERE id = ? AND (org_id = ? OR org_id IS NULL)",
                (scope_id, org_id),
            ).fetchone()
            is not None
        )
    if not in_org:
        raise ValueError("quota policy does not belong to this organization")
    return clean


def _preset_from_row(row: tuple) -> AgentPreset:
    (
        id_, org_id, name, description, system_prompt, model, skills, tools,
        quota_policy_id, status, created_at, updated_at, context_sources, mcp_servers,
    ) = row
    return AgentPreset(
        id=id_,
        org_id=org_id,
        name=name,
        description=description,
        system_prompt=system_prompt,
        model=model,
        skills=tuple(json.loads(skills or "[]")),
        tools=tuple(json.loads(tools or "[]")),
        context_sources=tuple(json.loads(context_sources or "[]")),
        mcp_servers=tuple(json.loads(mcp_servers or "[]")),
        quota_policy_id=quota_policy_id,
        status=status,
        created_at=created_at,
        updated_at=updated_at,
    )


# --- CRUD --------------------------------------------------------------------


def create_preset(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    name: str,
    description: str = "",
    system_prompt: str = "",
    model: str = "",
    skills: Sequence[str] = (),
    tools: Sequence[str] = (),
    context_sources: Sequence[str] = (),
    mcp_servers: Sequence[str] = (),
    quota_policy_id: str = "",
    created_by: str | None = None,
) -> str:
    clean_name = _validate_name(name)
    preset_id = f"preset_{uuid.uuid4().hex}"
    try:
        conn.execute(
            """
            INSERT INTO agent_presets (
                id, org_id, name, description, system_prompt, model,
                skills, tools, quota_policy_id, context_sources, mcp_servers, created_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                preset_id,
                org_id,
                clean_name,
                _validate_description(description),
                _validate_system_prompt(system_prompt),
                _validate_model(conn, org_id, model),
                _validate_list(skills, "skills", MAX_SKILLS),
                _validate_list(tools, "tools", MAX_TOOLS),
                _validate_quota_policy(conn, org_id, quota_policy_id),
                _validate_context_sources(conn, org_id, context_sources),
                _validate_mcp_servers(conn, org_id, mcp_servers),
                created_by,
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"preset name already exists in this organization: {clean_name}") from exc
    return preset_id


def get_preset(conn: sqlite3.Connection, org_id: str, preset_id: str) -> AgentPreset | None:
    row = conn.execute(
        f"SELECT {_PRESET_COLUMNS} FROM agent_presets WHERE org_id = ? AND id = ?",
        (org_id, preset_id),
    ).fetchone()
    return None if row is None else _preset_from_row(row)


def list_presets(conn: sqlite3.Connection, org_id: str) -> list[AgentPreset]:
    rows = conn.execute(
        f"SELECT {_PRESET_COLUMNS} FROM agent_presets WHERE org_id = ? ORDER BY name",
        (org_id,),
    ).fetchall()
    return [_preset_from_row(row) for row in rows]


def update_preset(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    preset_id: str,
    name: str | None = None,
    description: str | None = None,
    system_prompt: str | None = None,
    model: str | None = None,
    skills: Sequence[str] | None = None,
    tools: Sequence[str] | None = None,
    context_sources: Sequence[str] | None = None,
    mcp_servers: Sequence[str] | None = None,
    quota_policy_id: str | None = None,
) -> bool:
    """Change one preset's fields (None = leave unchanged); False when absent."""

    if get_preset(conn, org_id, preset_id) is None:
        return False
    updates: list[str] = []
    params: list[object] = []
    if name is not None:
        updates.append("name = ?")
        params.append(_validate_name(name))
    if description is not None:
        updates.append("description = ?")
        params.append(_validate_description(description))
    if system_prompt is not None:
        updates.append("system_prompt = ?")
        params.append(_validate_system_prompt(system_prompt))
    if model is not None:
        updates.append("model = ?")
        params.append(_validate_model(conn, org_id, model))
    if skills is not None:
        updates.append("skills = ?")
        params.append(_validate_list(skills, "skills", MAX_SKILLS))
    if tools is not None:
        updates.append("tools = ?")
        params.append(_validate_list(tools, "tools", MAX_TOOLS))
    if context_sources is not None:
        updates.append("context_sources = ?")
        params.append(_validate_context_sources(conn, org_id, context_sources))
    if mcp_servers is not None:
        updates.append("mcp_servers = ?")
        params.append(_validate_mcp_servers(conn, org_id, mcp_servers))
    if quota_policy_id is not None:
        updates.append("quota_policy_id = ?")
        params.append(_validate_quota_policy(conn, org_id, quota_policy_id))
    if not updates:
        return True
    updates.append("updated_at = CURRENT_TIMESTAMP")
    params.extend([preset_id, org_id])
    try:
        cursor = conn.execute(
            f"UPDATE agent_presets SET {', '.join(updates)} WHERE id = ? AND org_id = ?",
            params,
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("preset name already exists in this organization") from exc
    return cursor.rowcount > 0


def set_preset_status(
    conn: sqlite3.Connection, *, org_id: str, preset_id: str, status: str
) -> bool:
    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    cursor = conn.execute(
        """
        UPDATE agent_presets SET status = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND org_id = ?
        """,
        (status, preset_id, org_id),
    )
    return cursor.rowcount > 0


# --- assignments -------------------------------------------------------------


def _target_label(conn: sqlite3.Connection, target_type: str, target_id: str) -> str:
    if target_type == "user":
        row = conn.execute("SELECT username FROM users WHERE id = ?", (target_id,)).fetchone()
    else:
        row = conn.execute("SELECT name FROM teams WHERE id = ?", (target_id,)).fetchone()
    return row[0] if row else ""


def _validate_target(
    conn: sqlite3.Connection, org_id: str, target_type: str, target_id: str
) -> None:
    if target_type not in TARGET_TYPES:
        raise ValueError(f"target_type must be one of {TARGET_TYPES}")
    if target_type == "user":
        row = conn.execute(
            "SELECT 1 FROM users WHERE id = ? AND org_id = ?", (target_id, org_id)
        ).fetchone()
        if row is None:
            raise ValueError("user not found in this organization")
    else:
        row = conn.execute(
            "SELECT 1 FROM teams WHERE id = ? AND org_id = ?", (target_id, org_id)
        ).fetchone()
        if row is None:
            raise ValueError("team not found in this organization")


def assign_preset(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    preset_id: str,
    target_type: str,
    target_id: str,
) -> bool:
    """Bind a preset to a team/user, replacing any preset already bound there."""

    if get_preset(conn, org_id, preset_id) is None:
        return False
    _validate_target(conn, org_id, target_type, target_id)
    conn.execute(
        """
        INSERT INTO agent_preset_assignments (org_id, target_type, target_id, preset_id)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (org_id, target_type, target_id) DO UPDATE SET
            preset_id = excluded.preset_id,
            assigned_at = CURRENT_TIMESTAMP
        """,
        (org_id, target_type, target_id, preset_id),
    )
    return True


def unassign_preset(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    preset_id: str,
    target_type: str,
    target_id: str,
) -> bool:
    cursor = conn.execute(
        """
        DELETE FROM agent_preset_assignments
        WHERE org_id = ? AND preset_id = ? AND target_type = ? AND target_id = ?
        """,
        (org_id, preset_id, target_type, target_id),
    )
    return cursor.rowcount > 0


def list_assignments(conn: sqlite3.Connection, org_id: str) -> list[PresetAssignment]:
    rows = conn.execute(
        """
        SELECT a.preset_id, a.target_type, a.target_id,
               CASE a.target_type
                   WHEN 'user' THEN COALESCE((SELECT username FROM users u WHERE u.id = a.target_id), '')
                   ELSE COALESCE((SELECT name FROM teams t WHERE t.id = a.target_id), '')
               END AS target_label,
               a.assigned_at
        FROM agent_preset_assignments a
        WHERE a.org_id = ?
        ORDER BY a.target_type, a.target_id
        """,
        (org_id,),
    ).fetchall()
    return [
        PresetAssignment(
            preset_id=row[0],
            target_type=row[1],
            target_id=row[2],
            target_label=row[3],
            assigned_at=row[4],
        )
        for row in rows
    ]


# --- resolution --------------------------------------------------------------


def _active_assigned_preset(
    conn: sqlite3.Connection, org_id: str, target_type: str, target_id: str
) -> AgentPreset | None:
    row = conn.execute(
        f"""
        SELECT {', '.join('p.' + column.strip() for column in _PRESET_COLUMNS.split(','))}
        FROM agent_preset_assignments a
        JOIN agent_presets p ON p.id = a.preset_id AND p.org_id = a.org_id
        WHERE a.org_id = ? AND a.target_type = ? AND a.target_id = ? AND p.status = 'active'
        """,
        (org_id, target_type, target_id),
    ).fetchone()
    return None if row is None else _preset_from_row(row)


def resolve_effective_preset(
    conn: sqlite3.Connection, org_id: str, user_id: str
) -> EffectivePreset | None:
    """Resolve one user's preset: own assignment first, then the team chain."""

    user = conn.execute(
        "SELECT team_id FROM users WHERE id = ? AND org_id = ?", (user_id, org_id)
    ).fetchone()
    if user is None:
        return None
    own = _active_assigned_preset(conn, org_id, "user", user_id)
    if own is not None:
        return EffectivePreset(
            preset=own,
            target_type="user",
            target_id=user_id,
            target_label=_target_label(conn, "user", user_id),
        )
    team_id: str | None = user[0]
    seen: set[str] = set()
    while team_id and team_id not in seen and len(seen) < MAX_TREE_DEPTH:
        seen.add(team_id)
        preset = _active_assigned_preset(conn, org_id, "team", team_id)
        if preset is not None:
            return EffectivePreset(
                preset=preset,
                target_type="team",
                target_id=team_id,
                target_label=_target_label(conn, "team", team_id),
            )
        parent = conn.execute(
            "SELECT parent_id FROM teams WHERE id = ? AND org_id = ?", (team_id, org_id)
        ).fetchone()
        team_id = parent[0] if parent else None
    return None


__all__ = [
    "TARGET_TYPES",
    "STATUSES",
    "AgentPreset",
    "EffectivePreset",
    "PresetAssignment",
    "assign_preset",
    "create_preset",
    "get_preset",
    "list_assignments",
    "list_presets",
    "resolve_effective_preset",
    "set_preset_status",
    "unassign_preset",
    "update_preset",
]
