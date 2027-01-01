"""Organization-level managed settings (A3-2 v1: ``limits`` + W20 ``locked``).

An org may TIGHTEN how long its machine credentials live (``limits``) and,
since W20, LOCK the toolset its gated runtimes may even ask about
(``locked_tools``): the gate's candidate set becomes the intersection of the
lock with the user's request — the lock wins over user intent, and an empty
intersection refuses the run. The ceiling itself is a code constant; an org
admin can only come down from it, and an org without rows behaves exactly as
before. Every change lands in the audit chain.

``maxRuntimeMode`` clipping remains unimplemented: no consumer exists yet.
"""

from __future__ import annotations

import json
import sqlite3

from .audit import record_event

#: Hard ceiling: nobody, not even a platform admin, extends past one hour.
HARD_MAX_TTL_SECONDS = 3600

#: Runtime permission-mode ceiling ladder (W29). ``plan`` is a read-only
#: parallel mode, not a capability step, so it stays out of the ladder.
RUNTIME_MODES: tuple[str, ...] = ("default", "acceptEdits", "bypassPermissions")
MODE_RANK: dict[str, int] = {mode: rank for rank, mode in enumerate(RUNTIME_MODES)}


class ManagedSettingsError(Exception):
    """A managed-settings refusal safe to surface to the client."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _parse_locked_tools(raw: str) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    return [item for item in parsed if isinstance(item, str) and item]


def get_managed_settings(conn: sqlite3.Connection, org_id: str) -> dict:
    """Effective settings for one org: stored values or the hard default."""

    row = conn.execute(
        "SELECT agent_token_max_ttl, delegation_max_ttl, locked_tools, "
        "max_runtime_mode FROM managed_settings WHERE org_id = ?",
        (org_id,),
    ).fetchone()
    if row is None:
        return {
            "agent_token_max_ttl": HARD_MAX_TTL_SECONDS,
            "delegation_max_ttl": HARD_MAX_TTL_SECONDS,
            "locked_tools": [],
            "max_runtime_mode": "",
            "configured": False,
        }
    return {
        "agent_token_max_ttl": row[0] or HARD_MAX_TTL_SECONDS,
        "delegation_max_ttl": row[1] or HARD_MAX_TTL_SECONDS,
        "locked_tools": _parse_locked_tools(row[2] or ""),
        "max_runtime_mode": row[3] or "",
        "configured": True,
    }


def effective_max_runtime_mode(conn: sqlite3.Connection, org_id: str) -> str | None:
    """The org's runtime-mode ceiling, or None when unset.

    ''/unset means no ceiling: the CLI passes the requested mode through
    untouched (the clamping itself lives on the CLI side, W29).
    """

    mode = get_managed_settings(conn, org_id)["max_runtime_mode"]
    return mode or None


def effective_locked_tools(conn: sqlite3.Connection, org_id: str) -> list[str] | None:
    """The org's locked toolset, or None when nothing is locked.

    The distinction matters: an empty lock [] means "cleared, no lock"
    (get returns []), while None is never returned by this helper — callers
    treat a non-empty list as the lock and anything else as no lock.
    """

    locked = get_managed_settings(conn, org_id)["locked_tools"]
    return locked or None


def clamp_ttl(requested: int, limit: int) -> int:
    """Tighten a requested TTL to the org limit (never widen)."""

    return max(1, min(requested, limit))


def _validate_locked_tools(value: object) -> list[str] | None:
    """None = unchanged; a deduplicated list = the new lock (empty clears it)."""

    if value is None:
        return None
    if not isinstance(value, list):
        raise ManagedSettingsError("locked_tools must be a list of tool names")
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ManagedSettingsError("locked_tools entries must be non-empty strings")
        name = item.strip()
        if name not in cleaned:
            cleaned.append(name)
    return cleaned


def upsert_managed_settings(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    actor_id: str,
    agent_token_max_ttl: int | None = None,
    delegation_max_ttl: int | None = None,
    locked_tools: list[str] | None = None,
    max_runtime_mode: str | None = None,
) -> dict:
    """Store an org's settings (only the keys provided change). Caller commits.

    Values must sit in (0, HARD_MAX_TTL_SECONDS]: org admins tighten, they
    do not extend past the ceiling. ``locked_tools`` (when given) locks the
    gated runtime's candidate toolset; an empty list clears the lock.
    ``max_runtime_mode`` (when given) caps the claude permission mode; ''
    clears the cap.
    """

    changes: dict = {}
    for key, value in (
        ("agent_token_max_ttl", agent_token_max_ttl),
        ("delegation_max_ttl", delegation_max_ttl),
    ):
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int):
            raise ManagedSettingsError(f"{key} must be an integer")
        if value <= 0 or value > HARD_MAX_TTL_SECONDS:
            raise ManagedSettingsError(
                f"{key} must be within (0, {HARD_MAX_TTL_SECONDS}] — orgs can only "
                "tighten the default ceiling"
            )
        changes[key] = value
    new_locked = _validate_locked_tools(locked_tools)
    if new_locked is not None:
        changes["locked_tools"] = new_locked
    if max_runtime_mode is not None:
        if max_runtime_mode != "" and max_runtime_mode not in MODE_RANK:
            raise ManagedSettingsError(
                "max_runtime_mode must be one of "
                f"{', '.join(RUNTIME_MODES)} (or empty to clear)"
            )
        changes["max_runtime_mode"] = max_runtime_mode
    if not changes:
        raise ManagedSettingsError("at least one setting must be provided")

    current = get_managed_settings(conn, org_id)
    merged = {
        "agent_token_max_ttl": changes.get(
            "agent_token_max_ttl", current["agent_token_max_ttl"]
        ),
        "delegation_max_ttl": changes.get(
            "delegation_max_ttl", current["delegation_max_ttl"]
        ),
        "locked_tools": changes.get("locked_tools", current["locked_tools"]),
        "max_runtime_mode": changes.get(
            "max_runtime_mode", current["max_runtime_mode"]
        ),
    }
    conn.execute(
        """
        INSERT INTO managed_settings
            (org_id, agent_token_max_ttl, delegation_max_ttl, locked_tools,
             max_runtime_mode, updated_by)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(org_id) DO UPDATE SET
            agent_token_max_ttl = excluded.agent_token_max_ttl,
            delegation_max_ttl = excluded.delegation_max_ttl,
            locked_tools = excluded.locked_tools,
            max_runtime_mode = excluded.max_runtime_mode,
            updated_by = excluded.updated_by,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            org_id,
            merged["agent_token_max_ttl"],
            merged["delegation_max_ttl"],
            json.dumps(merged["locked_tools"]),
            merged["max_runtime_mode"],
            actor_id,
        ),
    )
    record_event(
        conn,
        action="managed_settings.updated",
        actor_id=actor_id,
        org_id=org_id,
        target=org_id,
        detail={"changes": changes, "effective": merged},
        initiator_type="user",
        initiator_id=actor_id,
    )
    return {**merged, "configured": True}


__all__ = [
    "HARD_MAX_TTL_SECONDS",
    "MODE_RANK",
    "RUNTIME_MODES",
    "ManagedSettingsError",
    "clamp_ttl",
    "effective_locked_tools",
    "effective_max_runtime_mode",
    "get_managed_settings",
    "upsert_managed_settings",
]
