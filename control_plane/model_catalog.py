"""Enterprise model catalog: the control plane's registry of gateway-visible models.

Each row binds a gateway-facing model name to one upstream chat-completions URL,
the upstream model id it maps to, and the credential-pool provider whose keys
authorize the call. The catalog is org-scoped: admins manage their org's rows,
and the model gateway (``model_gateway.py``) serves only active rows of the
caller's own org.
"""

from __future__ import annotations

import re
import sqlite3
import uuid
from dataclasses import dataclass

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}$")
STATUSES = ("active", "disabled")

_COLUMNS = "id, org_id, name, display_name, provider, upstream_url, upstream_model, status"


@dataclass(frozen=True, slots=True)
class ModelEntry:
    id: str
    org_id: str
    name: str
    display_name: str
    provider: str
    upstream_url: str
    upstream_model: str
    status: str


def _row_to_entry(row: tuple) -> ModelEntry:
    return ModelEntry(*row[:8])


def _validate_name(name: str) -> str:
    name = name.strip()
    if not _NAME_RE.match(name):
        raise ValueError("model name must match [A-Za-z0-9][A-Za-z0-9._:/-]{0,63}")
    return name


def _validate_provider(provider: str) -> str:
    provider = provider.strip()
    if not provider:
        raise ValueError("provider is required")
    return provider


def _validate_upstream_url(upstream_url: str) -> str:
    upstream_url = upstream_url.strip()
    if not upstream_url.startswith(("http://", "https://")):
        raise ValueError("upstream_url must start with http:// or https://")
    return upstream_url


def _validate_upstream_model(upstream_model: str) -> str:
    upstream_model = upstream_model.strip()
    if not upstream_model:
        raise ValueError("upstream_model must not be empty")
    return upstream_model


def create_model(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    name: str,
    provider: str,
    upstream_url: str,
    display_name: str = "",
    upstream_model: str | None = None,
) -> str:
    """Register one model entry; returns the new id. Caller commits."""

    name = _validate_name(name)
    provider = _validate_provider(provider)
    upstream_url = _validate_upstream_url(upstream_url)
    upstream_model = _validate_upstream_model(upstream_model or name)
    display_name = (display_name or "").strip() or name
    model_id = f"model_{uuid.uuid4().hex}"
    try:
        conn.execute(
            """
            INSERT INTO models (id, org_id, name, display_name, provider, upstream_url, upstream_model)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (model_id, org_id, name, display_name, provider, upstream_url, upstream_model),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"model name already exists in this organization: {name}") from exc
    return model_id


def list_models(conn: sqlite3.Connection, org_id: str) -> list[ModelEntry]:
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM models WHERE org_id = ? ORDER BY name",
        (org_id,),
    ).fetchall()
    return [_row_to_entry(row) for row in rows]


def list_active_models(conn: sqlite3.Connection, org_id: str) -> list[ModelEntry]:
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM models WHERE org_id = ? AND status = 'active' ORDER BY name",
        (org_id,),
    ).fetchall()
    return [_row_to_entry(row) for row in rows]


def resolve_active_model(
    conn: sqlite3.Connection, org_id: str, name: str
) -> ModelEntry | None:
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM models WHERE org_id = ? AND name = ? AND status = 'active'",
        (org_id, name),
    ).fetchone()
    return _row_to_entry(row) if row is not None else None


def get_model(conn: sqlite3.Connection, org_id: str, model_id: str) -> ModelEntry | None:
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM models WHERE org_id = ? AND id = ?",
        (org_id, model_id),
    ).fetchone()
    return _row_to_entry(row) if row is not None else None


def set_model_status(
    conn: sqlite3.Connection, *, org_id: str, model_id: str, status: str
) -> bool:
    """Enable/disable an org's model entry; False when it does not exist there."""

    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    cursor = conn.execute(
        """
        UPDATE models SET status = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND org_id = ?
        """,
        (status, model_id, org_id),
    )
    return cursor.rowcount > 0


def update_model(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    model_id: str,
    display_name: str | None = None,
    provider: str | None = None,
    upstream_url: str | None = None,
    upstream_model: str | None = None,
) -> bool:
    """Change routing/display fields of an org's entry; False when absent."""

    updates: list[str] = []
    params: list[str] = []
    if display_name is not None:
        updates.append("display_name = ?")
        params.append(display_name.strip())
    if provider is not None:
        updates.append("provider = ?")
        params.append(_validate_provider(provider))
    if upstream_url is not None:
        updates.append("upstream_url = ?")
        params.append(_validate_upstream_url(upstream_url))
    if upstream_model is not None:
        updates.append("upstream_model = ?")
        params.append(_validate_upstream_model(upstream_model))
    if not updates:
        return get_model(conn, org_id, model_id) is not None
    updates.append("updated_at = CURRENT_TIMESTAMP")
    params.extend([model_id, org_id])
    cursor = conn.execute(
        f"UPDATE models SET {', '.join(updates)} WHERE id = ? AND org_id = ?",
        params,
    )
    return cursor.rowcount > 0


__all__ = [
    "STATUSES",
    "ModelEntry",
    "create_model",
    "get_model",
    "list_active_models",
    "list_models",
    "resolve_active_model",
    "set_model_status",
    "update_model",
]
