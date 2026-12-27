"""Resource-level grants: per-resource delegation on top of module permissions (V1.1 B8).

Module permission codes (``presets.manage``, ``skills.manage``, ``context.manage``,
``models.manage``, ``credentials.manage``) authorize acting on *every* resource of
a type. ``resource_grants`` adds per-resource authorization for named principals
(a user or a team; a user inherits grants of its team and every ancestor team):

* ``access`` — see/use one resource beyond role-based ``visible_roles``:
  ``context_source``, ``mcp_server`` and ``model`` in the gateway (role match OR
  grant), and ``credential`` where an org credential that has **any** grant turns
  into a whitelist: only granted users/teams may check it out. An org credential
  with zero grants stays shared across the organization (unchanged behavior).
* ``manage`` — administer one resource (update / status / assign / bind) without
  holding the module permission. ``preset`` and ``skill`` already have user/team
  assignments for *use*, so they only accept ``manage`` grants.

``can_manage`` implements module permission OR manage grant OR resource owner
(the user recorded as ``created_by`` on the resource row); ``can_access``
implements role visibility OR access grant OR ownership. Grant administration
(see ``resource_grant_api.py``) stays with the module permission holder — a
delegated manager cannot re-delegate.

Grants may carry ``expires_at`` (UTC ``YYYY-MM-DDTHH:MM:SSZ``). An expired grant
is kept for the audit trail but matches nothing: ``has_grant`` / ``can_access`` /
``can_manage`` / ``granted_resource_ids`` ignore it, and a credential whose only
grants have expired drops back out of whitelist mode.
"""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone

from .rbac import has_permission

RESOURCE_PERMISSIONS: dict[str, str] = {
    "preset": "presets.manage",
    "skill": "skills.manage",
    "context_source": "context.manage",
    "mcp_server": "context.manage",
    "model": "models.manage",
    "credential": "credentials.manage",
}

# Types whose resources carry role-based visibility gaps that an ``access`` grant
# fills (preset/skill use is already targeted by their assignment tables).
ACCESS_TYPES = frozenset({"context_source", "mcp_server", "model", "credential"})
LEVELS = ("access", "manage")
PRINCIPAL_TYPES = ("user", "team")

_RESOURCE_TABLES = {
    "preset": "agent_presets",
    "skill": "skill_packages",
    "context_source": "context_sources",
    "mcp_server": "mcp_servers",
    "model": "models",
    "credential": "credentials",
}


@dataclass(frozen=True, slots=True)
class ResourceGrant:
    id: str
    resource_type: str
    resource_id: str
    principal_type: str
    principal_id: str
    principal_label: str
    level: str
    granted_by: str | None
    created_at: str
    expires_at: str | None = None
    expired: bool = False


def now_utc() -> str:
    """Current UTC instant in the stored expiry format."""

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_expiry(value: str | None) -> str | None:
    """Validate an ISO-8601 ``expires_at`` → UTC ``YYYY-MM-DDTHH:MM:SSZ`` or None.

    Empty values mean "no expiry". The instant must carry a timezone offset and
    lie strictly in the future.
    """

    if value is None or not value.strip():
        return None
    raw = value.strip()
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("expires_at must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError("expires_at must include a timezone offset")
    normalized = parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if normalized <= now_utc():
        raise ValueError("expires_at must be in the future")
    return normalized


def _is_expired(expires_at: str | None, now: str) -> bool:
    return expires_at is not None and expires_at <= now


def team_chain(conn: sqlite3.Connection, org_id: str, team_id: str) -> list[str]:
    """A team plus every ancestor team (cycle-safe)."""

    chain: list[str] = []
    seen: set[str] = set()
    current: str | None = team_id
    while current and current not in seen:
        row = conn.execute(
            "SELECT parent_id FROM teams WHERE id = ? AND org_id = ?", (current, org_id)
        ).fetchone()
        if row is None:
            break
        seen.add(current)
        chain.append(current)
        current = row[0]
    return chain


def principal_refs(conn: sqlite3.Connection, org_id: str, user_id: str) -> list[tuple[str, str]]:
    """Grant principal keys that apply to a user: itself and its team chain."""

    refs = [("user", user_id)]
    row = conn.execute(
        "SELECT team_id FROM users WHERE id = ? AND org_id = ?", (user_id, org_id)
    ).fetchone()
    if row is not None and row[0]:
        refs.extend(("team", team_id) for team_id in team_chain(conn, org_id, row[0]))
    return refs


def _matching_grants(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    resource_type: str,
    resource_id: str | None,
    user_id: str,
) -> list[tuple[str, str, str]]:
    """Rows ``(resource_id, principal_type, principal_id, level)`` matching the user."""

    refs = principal_refs(conn, org_id, user_id)
    user_ids = [pid for ptype, pid in refs if ptype == "user"]
    team_ids = [pid for ptype, pid in refs if ptype == "team"]
    clauses = ["(principal_type = 'user' AND principal_id = ?)"]
    params: list[object] = [org_id, resource_type]
    resource_clause = ""
    if resource_id is not None:
        resource_clause = " AND resource_id = ?"
        params.append(resource_id)
    params.append(now_utc())
    params.extend(user_ids)
    if team_ids:
        clauses.append(
            f"(principal_type = 'team' AND principal_id IN ({', '.join('?' for _ in team_ids)}))"
        )
        params.extend(team_ids)
    rows = conn.execute(
        f"""
        SELECT resource_id, principal_type, principal_id, level
        FROM resource_grants
        WHERE org_id = ? AND resource_type = ?{resource_clause}
          AND (expires_at IS NULL OR expires_at > ?)
          AND ({' OR '.join(clauses)})
        """,
        params,
    ).fetchall()
    return [(row[0], row[1], row[2], row[3]) for row in rows]


def has_grant(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    resource_type: str,
    resource_id: str,
    user_id: str,
    level: str = "access",
) -> bool:
    """True when the user (or its team chain) holds ``level`` on the resource.

    ``manage`` satisfies an ``access`` check; ``access`` never satisfies ``manage``.
    """

    accepted = ("manage",) if level == "manage" else ("access", "manage")
    rows = _matching_grants(
        conn, org_id=org_id, resource_type=resource_type, resource_id=resource_id, user_id=user_id
    )
    return any(row[3] in accepted for row in rows)


def is_owner(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    resource_type: str,
    resource_id: str,
    user_id: str,
) -> bool:
    """True when the user is recorded as ``created_by`` on the resource row."""

    table = _RESOURCE_TABLES.get(resource_type)
    if table is None:
        return False
    row = conn.execute(
        f"SELECT created_by FROM {table} WHERE id = ? AND org_id = ?", (resource_id, org_id)
    ).fetchone()
    return row is not None and row[0] is not None and row[0] == user_id


def can_access(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    resource_type: str,
    resource_id: str,
    user_id: str,
    role_ids: set[str],
    visible_roles: Sequence[str] = (),
) -> bool:
    """Role-based visibility OR a resource-level access/manage grant OR ownership."""

    if not visible_roles or set(visible_roles) & role_ids:
        return True
    if has_grant(
        conn, org_id=org_id, resource_type=resource_type, resource_id=resource_id, user_id=user_id
    ):
        return True
    return is_owner(
        conn, org_id=org_id, resource_type=resource_type, resource_id=resource_id, user_id=user_id
    )


def can_manage(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    resource_type: str,
    resource_id: str,
    actor_id: str,
) -> bool:
    """Module permission OR a manage grant on this resource OR ownership."""

    permission = RESOURCE_PERMISSIONS[resource_type]
    if has_permission(conn, actor_id, permission):
        return True
    if has_grant(
        conn,
        org_id=org_id,
        resource_type=resource_type,
        resource_id=resource_id,
        user_id=actor_id,
        level="manage",
    ):
        return True
    return is_owner(
        conn, org_id=org_id, resource_type=resource_type, resource_id=resource_id, user_id=actor_id
    )


def granted_resource_ids(
    conn: sqlite3.Connection, *, org_id: str, resource_type: str, user_id: str
) -> set[str]:
    """Resource ids of one type the user may access through a grant."""

    rows = _matching_grants(
        conn, org_id=org_id, resource_type=resource_type, resource_id=None, user_id=user_id
    )
    return {row[0] for row in rows if row[3] in ("access", "manage")}


def restricted_resource_ids(
    conn: sqlite3.Connection, *, org_id: str, resource_type: str
) -> set[str]:
    """Resource ids that have at least one grant row (whitelist-mode resources)."""

    rows = conn.execute(
        """
        SELECT DISTINCT resource_id FROM resource_grants
        WHERE org_id = ? AND resource_type = ?
          AND (expires_at IS NULL OR expires_at > ?)
        """,
        (org_id, resource_type, now_utc()),
    ).fetchall()
    return {row[0] for row in rows}


# --- store --------------------------------------------------------------------


def _resource_exists(conn: sqlite3.Connection, org_id: str, resource_type: str, resource_id: str) -> bool:
    table = _RESOURCE_TABLES[resource_type]
    row = conn.execute(
        f"SELECT 1 FROM {table} WHERE id = ? AND org_id = ?", (resource_id, org_id)
    ).fetchone()
    return row is not None


def _principal_label(conn: sqlite3.Connection, org_id: str, principal_type: str, principal_id: str) -> str | None:
    if principal_type == "user":
        row = conn.execute(
            "SELECT username FROM users WHERE id = ? AND org_id = ?", (principal_id, org_id)
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT name FROM teams WHERE id = ? AND org_id = ?", (principal_id, org_id)
        ).fetchone()
    return None if row is None else row[0]


def _validate_request(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    resource_type: str,
    resource_id: str,
    principal_type: str,
    principal_id: str,
    level: str,
) -> None:
    if resource_type not in RESOURCE_PERMISSIONS:
        raise ValueError(f"resource_type must be one of {sorted(RESOURCE_PERMISSIONS)}")
    if principal_type not in PRINCIPAL_TYPES:
        raise ValueError(f"principal_type must be one of {PRINCIPAL_TYPES}")
    if level not in LEVELS:
        raise ValueError(f"level must be one of {LEVELS}")
    if level == "access" and resource_type not in ACCESS_TYPES:
        raise ValueError(f"{resource_type} grants only support level=manage (use assignments for use)")
    if not _resource_exists(conn, org_id, resource_type, resource_id):
        raise LookupError(f"{resource_type} not found")
    if _principal_label(conn, org_id, principal_type, principal_id) is None:
        raise LookupError(f"{principal_type} not found")


def list_grants(
    conn: sqlite3.Connection, org_id: str, resource_type: str, resource_id: str
) -> list[ResourceGrant]:
    rows = conn.execute(
        """
        SELECT g.id, g.resource_type, g.resource_id, g.principal_type, g.principal_id,
               g.level, g.granted_by, g.created_at, g.expires_at,
               CASE WHEN g.principal_type = 'user'
                    THEN (SELECT username FROM users WHERE id = g.principal_id)
                    ELSE (SELECT name FROM teams WHERE id = g.principal_id) END
        FROM resource_grants g
        WHERE g.org_id = ? AND g.resource_type = ? AND g.resource_id = ?
        ORDER BY g.principal_type, g.principal_id
        """,
        (org_id, resource_type, resource_id),
    ).fetchall()
    now = now_utc()
    return [
        ResourceGrant(
            id=row[0],
            resource_type=row[1],
            resource_id=row[2],
            principal_type=row[3],
            principal_id=row[4],
            level=row[5],
            granted_by=row[6],
            created_at=row[7],
            expires_at=row[8],
            expired=_is_expired(row[8], now),
            principal_label=row[9] or row[4],
        )
        for row in rows
    ]


def grant_resource(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    resource_type: str,
    resource_id: str,
    principal_type: str,
    principal_id: str,
    level: str = "access",
    granted_by: str | None = None,
    expires_at: str | None = None,
) -> str:
    """Create or update (level, expiry) one grant; returns the grant id.

    ``expires_at`` (ISO-8601 with offset, strictly in the future) is left
    untouched when omitted; pass ``""`` to clear an existing expiry. Validation
    failures raise :class:`ValueError`.
    """

    _validate_request(
        conn,
        org_id=org_id,
        resource_type=resource_type,
        resource_id=resource_id,
        principal_type=principal_type,
        principal_id=principal_id,
        level=level,
    )
    clean_expiry = normalize_expiry(expires_at) if expires_at is not None else None
    grant_id = f"rg_{uuid.uuid4().hex}"
    conn.execute(
        """
        INSERT INTO resource_grants
            (id, org_id, resource_type, resource_id, principal_type, principal_id, level,
             granted_by, expires_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (resource_type, resource_id, principal_type, principal_id)
        DO UPDATE SET level = excluded.level, granted_by = excluded.granted_by,
                      expires_at = excluded.expires_at
        """,
        (
            grant_id, org_id, resource_type, resource_id, principal_type, principal_id, level,
            granted_by, clean_expiry,
        ),
    )
    row = conn.execute(
        """
        SELECT id FROM resource_grants
        WHERE resource_type = ? AND resource_id = ? AND principal_type = ? AND principal_id = ?
        """,
        (resource_type, resource_id, principal_type, principal_id),
    ).fetchone()
    return row[0] if row else grant_id


def revoke_grant(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    resource_type: str,
    resource_id: str,
    principal_type: str,
    principal_id: str,
) -> bool:
    cursor = conn.execute(
        """
        DELETE FROM resource_grants
        WHERE org_id = ? AND resource_type = ? AND resource_id = ?
          AND principal_type = ? AND principal_id = ?
        """,
        (org_id, resource_type, resource_id, principal_type, principal_id),
    )
    return cursor.rowcount > 0


def serialize_grant(grant: ResourceGrant) -> dict:
    return {
        "id": grant.id,
        "principal_type": grant.principal_type,
        "principal_id": grant.principal_id,
        "principal_label": grant.principal_label,
        "level": grant.level,
        "granted_by": grant.granted_by,
        "created_at": grant.created_at,
        "expires_at": grant.expires_at,
        "expired": grant.expired,
    }


__all__ = [
    "ACCESS_TYPES",
    "LEVELS",
    "PRINCIPAL_TYPES",
    "RESOURCE_PERMISSIONS",
    "ResourceGrant",
    "can_access",
    "can_manage",
    "grant_resource",
    "granted_resource_ids",
    "has_grant",
    "is_owner",
    "list_grants",
    "normalize_expiry",
    "now_utc",
    "principal_refs",
    "restricted_resource_ids",
    "revoke_grant",
    "serialize_grant",
    "team_chain",
]
