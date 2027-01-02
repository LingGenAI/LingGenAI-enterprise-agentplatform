"""Service accounts and service tokens: non-human org identities (V1.1 B7).

A service account is an organization-owned principal for system-to-system
integration. It is not a user (no seat, no password, no console login): admins
grant it one or more org roles (built-in or custom) through
``service_account_roles`` — ``rbac.has_permission`` / ``user_role_names`` /
``model_catalog.user_role_ids`` union both user and service-account roles, so
role-based visibility (models, context sources, presets, skills) works for a
service account exactly as for a user.

Credentials are **service tokens**: prefix ``eap_svc_``, plaintext shown once at
creation, only the SHA-256 digest stored, bounded by an explicit expiry (1-365
days) and a scope. V1.2 C5 splits the scope catalog (``SERVICE_TOKEN_SCOPES``):

* ``agent.use`` — the gateway surface (model gateway, context service, presets,
  skills, MCP proxy and the platform MCP endpoint): the historical default;
* ``agent.read`` — the gateway's read-only surface (model listing, bootstrap,
  preset, skills, retrieval) without chat completions or MCP tool calls;
* ``console.read`` — the management plane's audit surface (``GET /audit/search``,
  ``GET /audit/integrity``, ``GET /audit/export``), still gated per route by the
  account's roles (e.g. ``audit.view``).

Like PATs they authenticate on the gateway via ``tokens.verify_gateway_token``;
management routes keep requiring an interactive session except the audit routes
above, which accept a ``console.read`` token through ``console_actor``. A revoked
token, an expired token or a disabled service account all fail closed
(``verify_service_token`` returns None → 401).

All write helpers run on the caller's connection and do not commit.
"""

from __future__ import annotations

import secrets
import sqlite3
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .model_catalog import resolve_role_ids
from .security import token_digest

SERVICE_TOKEN_PREFIX = "eap_svc_"
SERVICE_TOKEN_SCOPES = ("agent.use", "agent.read", "console.read")
GATEWAY_READ_SCOPES = ("agent.use", "agent.read")
DEFAULT_SCOPES = ("agent.use",)
DEFAULT_TTL_DAYS = 90
MAX_TTL_DAYS = 365
STATUSES = ("active", "disabled")

_ACCOUNT_COLUMNS = "id, org_id, name, description, status, last_used_at, created_at, updated_at"


def _parse(raw: str) -> datetime:
    moment = datetime.fromisoformat(raw)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class ServiceAccount:
    id: str
    org_id: str
    name: str
    description: str
    status: str
    last_used_at: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class IssuedServiceToken:
    """The only place the plaintext service token appears: returned once."""

    token_id: str
    token: str
    name: str
    scopes: tuple[str, ...]
    expires_at: datetime


def _validate_name(name: str) -> str:
    clean = (name or "").strip()
    if not clean or len(clean) > 80:
        raise ValueError("name must be 1-80 characters")
    return clean


def _validate_description(description: str) -> str:
    clean = (description or "").strip()
    if len(clean) > 200:
        raise ValueError("description must be at most 200 characters")
    return clean


def _account_from_row(row: tuple) -> ServiceAccount:
    return ServiceAccount(
        id=row[0],
        org_id=row[1],
        name=row[2],
        description=row[3],
        status=row[4],
        last_used_at=row[5],
        created_at=row[6],
        updated_at=row[7],
    )


def create_service_account(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    name: str,
    description: str = "",
    roles: Sequence[str] = (),
    created_by: str | None = None,
    account_id: str | None = None,
) -> str:
    """Create a service account (unique name per org) and assign its roles."""

    clean_name = _validate_name(name)
    clean_description = _validate_description(description)
    role_ids = resolve_role_ids(conn, org_id, roles)
    sa_id = account_id or f"sa_{uuid.uuid4().hex}"
    try:
        conn.execute(
            """
            INSERT INTO service_accounts (id, org_id, name, description, created_by)
            VALUES (?, ?, ?, ?, ?)
            """,
            (sa_id, org_id, clean_name, clean_description, created_by),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(
            f"a service account named {clean_name!r} already exists in this organization"
        ) from exc
    for role_id in role_ids:
        conn.execute(
            "INSERT OR IGNORE INTO service_account_roles (service_account_id, role_id) VALUES (?, ?)",
            (sa_id, role_id),
        )
    return sa_id


def get_service_account(
    conn: sqlite3.Connection, org_id: str, account_id: str
) -> ServiceAccount | None:
    row = conn.execute(
        f"SELECT {_ACCOUNT_COLUMNS} FROM service_accounts WHERE org_id = ? AND id = ?",
        (org_id, account_id),
    ).fetchone()
    return None if row is None else _account_from_row(row)


def list_service_accounts(conn: sqlite3.Connection, org_id: str) -> list[ServiceAccount]:
    rows = conn.execute(
        f"SELECT {_ACCOUNT_COLUMNS} FROM service_accounts WHERE org_id = ? ORDER BY name, id",
        (org_id,),
    ).fetchall()
    return [_account_from_row(row) for row in rows]


def service_account_roles(conn: sqlite3.Connection, account_id: str) -> list[dict]:
    """Roles assigned to a service account as ``{"id","name"}`` dicts."""

    rows = conn.execute(
        """
        SELECT r.id, r.name FROM service_account_roles sar
        JOIN roles r ON r.id = sar.role_id
        WHERE sar.service_account_id = ?
        ORDER BY r.name
        """,
        (account_id,),
    ).fetchall()
    return [{"id": row[0], "name": row[1]} for row in rows]


def update_service_account(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    account_id: str,
    name: str | None = None,
    description: str | None = None,
    roles: Sequence[str] | None = None,
) -> bool:
    """Update a service account; ``roles`` replaces the whole role set."""

    account = get_service_account(conn, org_id, account_id)
    if account is None:
        return False
    updates: list[str] = []
    params: list[object] = []
    if name is not None:
        updates.append("name = ?")
        params.append(_validate_name(name))
    if description is not None:
        updates.append("description = ?")
        params.append(_validate_description(description))
    resolved_roles: list[str] | None = None
    if roles is not None:
        resolved_roles = resolve_role_ids(conn, org_id, roles)
    if updates:
        updates.append("updated_at = CURRENT_TIMESTAMP")
        params.extend([account_id, org_id])
        try:
            conn.execute(
                f"UPDATE service_accounts SET {', '.join(updates)} WHERE id = ? AND org_id = ?",
                params,
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("a service account with that name already exists") from exc
    if resolved_roles is not None:
        conn.execute(
            "DELETE FROM service_account_roles WHERE service_account_id = ?", (account_id,)
        )
        for role_id in resolved_roles:
            conn.execute(
                "INSERT OR IGNORE INTO service_account_roles (service_account_id, role_id) VALUES (?, ?)",
                (account_id, role_id),
            )
        conn.execute(
            "UPDATE service_accounts SET updated_at = CURRENT_TIMESTAMP WHERE id = ? AND org_id = ?",
            (account_id, org_id),
        )
    return True


def set_service_account_status(
    conn: sqlite3.Connection, *, org_id: str, account_id: str, status: str
) -> bool:
    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    cursor = conn.execute(
        """
        UPDATE service_accounts SET status = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND org_id = ?
        """,
        (status, account_id, org_id),
    )
    return cursor.rowcount > 0


# --- service tokens -----------------------------------------------------------


def create_service_token(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    service_account_id: str,
    name: str,
    expires_in_days: int = DEFAULT_TTL_DAYS,
    scopes: Sequence[str] = DEFAULT_SCOPES,
    now: datetime | None = None,
) -> IssuedServiceToken:
    """Issue a service token for an active service account; plaintext returned once."""

    account = get_service_account(conn, org_id, service_account_id)
    if account is None:
        raise LookupError("service account not found")
    if account.status != "active":
        raise ValueError("service account is disabled")
    clean_name = _validate_name(name)
    if not 1 <= expires_in_days <= MAX_TTL_DAYS:
        raise ValueError(f"expires_in_days must be between 1 and {MAX_TTL_DAYS}")
    unknown = [scope for scope in scopes if scope not in SERVICE_TOKEN_SCOPES]
    if unknown:
        raise ValueError(f"unknown scopes: {', '.join(sorted(set(unknown)))}")
    chosen = tuple(
        sorted(
            {scope for scope in scopes if scope in SERVICE_TOKEN_SCOPES},
            key=SERVICE_TOKEN_SCOPES.index,
        )
    )
    if not chosen:
        raise ValueError(f"scopes must be a non-empty subset of: {', '.join(SERVICE_TOKEN_SCOPES)}")
    moment = now or datetime.now(UTC)
    token = f"{SERVICE_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
    token_id = f"stk_{uuid.uuid4().hex}"
    expires_at = moment + timedelta(days=expires_in_days)
    try:
        conn.execute(
            """
            INSERT INTO service_tokens
                (id, service_account_id, org_id, name, token_hash, scopes, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                token_id,
                service_account_id,
                org_id,
                clean_name,
                token_digest(token),
                ",".join(chosen),
                expires_at.isoformat(),
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"a token named {clean_name!r} already exists") from exc
    return IssuedServiceToken(token_id, token, clean_name, chosen, expires_at)


def list_service_tokens(
    conn: sqlite3.Connection, org_id: str, service_account_id: str
) -> list[tuple]:
    """Token inventory rows without digests."""

    return conn.execute(
        """
        SELECT id, name, scopes, expires_at, last_used_at, created_at, status
        FROM service_tokens WHERE org_id = ? AND service_account_id = ?
        ORDER BY created_at, id
        """,
        (org_id, service_account_id),
    ).fetchall()


def revoke_service_token(
    conn: sqlite3.Connection, *, org_id: str, service_account_id: str, token_id: str
) -> bool:
    cursor = conn.execute(
        """
        UPDATE service_tokens SET status = 'revoked'
        WHERE id = ? AND org_id = ? AND service_account_id = ? AND status = 'active'
        """,
        (token_id, org_id, service_account_id),
    )
    return cursor.rowcount > 0


def verify_service_token(
    conn: sqlite3.Connection,
    token: str,
    *,
    now: datetime | None = None,
    require_any: Sequence[str] | None = None,
) -> tuple | None:
    """Return the gateway identity row for a live service token, else None.

    Mirrors ``sessions.verify_session`` / ``tokens.verify_pat``: the tuple is
    ``(token_id, service_account_id, expires_at, 'service', status, org_id, name)``.
    A disabled service account, revoked or expired token, or missing scope all
    fail closed; ``require_any=None`` keeps the historical ``agent.use`` check,
    otherwise the token's scopes must intersect it. Success touches
    ``last_used_at`` on the token and the account.
    """

    required = frozenset(require_any) if require_any is not None else frozenset({"agent.use"})
    if not token or not token.startswith(SERVICE_TOKEN_PREFIX):
        return None
    row = conn.execute(
        """
        SELECT st.id, st.service_account_id, st.expires_at, 'service', sa.status,
               st.org_id, sa.name, st.scopes
        FROM service_tokens st
        JOIN service_accounts sa ON sa.id = st.service_account_id
        WHERE st.token_hash = ? AND st.status = 'active'
        """,
        (token_digest(token),),
    ).fetchone()
    if row is None:
        return None
    moment = now or datetime.now(UTC)
    if _parse(row[2]) <= moment:
        return None
    if row[4] != "active":
        return None
    if not required.intersection(row[7].split(",")):
        return None
    stamp = moment.isoformat()
    conn.execute("UPDATE service_tokens SET last_used_at = ? WHERE id = ?", (stamp, row[0]))
    conn.execute(
        "UPDATE service_accounts SET last_used_at = ? WHERE id = ?",
        (stamp, row[1]),
    )
    return row[:7]


__all__ = [
    "DEFAULT_SCOPES",
    "DEFAULT_TTL_DAYS",
    "GATEWAY_READ_SCOPES",
    "MAX_TTL_DAYS",
    "SERVICE_TOKEN_PREFIX",
    "SERVICE_TOKEN_SCOPES",
    "STATUSES",
    "IssuedServiceToken",
    "ServiceAccount",
    "create_service_account",
    "create_service_token",
    "get_service_account",
    "list_service_accounts",
    "list_service_tokens",
    "revoke_service_token",
    "service_account_roles",
    "set_service_account_status",
    "update_service_account",
    "verify_service_token",
]
