"""Enterprise model catalog: the control plane's registry of gateway-visible models.

Each row binds a gateway-facing model name to one upstream chat-completions URL,
the upstream model id it maps to, and the credential-pool provider whose keys
authorize the call. The catalog is org-scoped: admins manage their org's rows,
and the model gateway (``model_gateway.py``) serves only active rows of the
caller's own org.

Rows may narrow visibility to a set of roles (``model_roles``): no rows means the
whole organization may use the model; otherwise only users holding one of those
roles see it in ``GET /v1/models`` or may call it. Optional per-1k-token prices
on a row are the org's own rates and take precedence over operator-set
``model_rates`` in the usage reports.
"""

from __future__ import annotations

import re
import sqlite3
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}$")
STATUSES = ("active", "disabled")
MODEL_KINDS = ("chat", "embedding")

_COLUMNS = (
    "id, org_id, name, display_name, provider, upstream_url, upstream_model, status, kind, "
    "input_price_per_1k, output_price_per_1k"
)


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
    kind: str = "chat"
    input_price_per_1k: float | None = None
    output_price_per_1k: float | None = None
    visible_roles: tuple[str, ...] = ()


def _row_to_entry(row: tuple) -> ModelEntry:
    (
        id_, org_id, name, display_name, provider, upstream_url, upstream_model,
        status, kind, price_in, price_out,
    ) = row[:11]
    return ModelEntry(
        id=id_,
        org_id=org_id,
        name=name,
        display_name=display_name,
        provider=provider,
        upstream_url=upstream_url,
        upstream_model=upstream_model,
        status=status,
        kind=kind or "chat",
        input_price_per_1k=price_in,
        output_price_per_1k=price_out,
    )


def _roles_by_model(conn: sqlite3.Connection, model_ids: list[str]) -> dict[str, tuple[str, ...]]:
    if not model_ids:
        return {}
    placeholders = ",".join("?" for _ in model_ids)
    rows = conn.execute(
        f"SELECT model_id, role_id FROM model_roles WHERE model_id IN ({placeholders}) ORDER BY role_id",
        model_ids,
    ).fetchall()
    grouped: dict[str, list[str]] = {}
    for model_id, role_id in rows:
        grouped.setdefault(model_id, []).append(role_id)
    return {model_id: tuple(roles) for model_id, roles in grouped.items()}


def _with_roles(conn: sqlite3.Connection, entries: list[ModelEntry]) -> list[ModelEntry]:
    roles = _roles_by_model(conn, [entry.id for entry in entries])
    return [replace(entry, visible_roles=roles.get(entry.id, ())) for entry in entries]


def _validate_name(name: str) -> str:
    name = name.strip()
    if not _NAME_RE.match(name):
        raise ValueError("model name must match [A-Za-z0-9][A-Za-z0-9._:/-]{0,63}")
    return name


def _validate_kind(kind: str) -> str:
    kind = kind.strip()
    if kind not in MODEL_KINDS:
        raise ValueError(f"kind must be one of {MODEL_KINDS}")
    return kind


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


def _validate_prices(
    input_price_per_1k: float | None, output_price_per_1k: float | None
) -> tuple[float | None, float | None]:
    """Prices are set together (both >= 0) or cleared together (both None)."""

    if input_price_per_1k is None and output_price_per_1k is None:
        return None, None
    if input_price_per_1k is None or output_price_per_1k is None:
        raise ValueError("input_price_per_1k and output_price_per_1k must be set together")
    if input_price_per_1k < 0 or output_price_per_1k < 0:
        raise ValueError("prices must be non-negative")
    return float(input_price_per_1k), float(output_price_per_1k)


def resolve_role_ids(
    conn: sqlite3.Connection, org_id: str, values: Sequence[str]
) -> list[str]:
    """Resolve role ids and role names to canonical role ids for this org."""

    resolved: set[str] = set()
    for raw in values:
        token = raw.strip()
        if not token:
            continue
        row = conn.execute(
            "SELECT id FROM roles WHERE id = ? AND (org_id IS NULL OR org_id = ?)",
            (token, org_id),
        ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT id FROM roles WHERE name = ? AND (org_id IS NULL OR org_id = ?)",
                (token, org_id),
            ).fetchone()
        if row is None:
            raise ValueError(f"unknown role: {token}")
        resolved.add(row[0])
    return sorted(resolved)


def create_model(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    name: str,
    provider: str,
    upstream_url: str,
    display_name: str = "",
    upstream_model: str | None = None,
    input_price_per_1k: float | None = None,
    output_price_per_1k: float | None = None,
    visible_roles: Sequence[str] = (),
    kind: str = "chat",
    created_by: str | None = None,
) -> str:
    """Register one model entry (chat or embedding); returns the new id. Caller commits."""

    name = _validate_name(name)
    kind = _validate_kind(kind)
    provider = _validate_provider(provider)
    upstream_url = _validate_upstream_url(upstream_url)
    upstream_model = _validate_upstream_model(upstream_model or name)
    display_name = (display_name or "").strip() or name
    price_in, price_out = _validate_prices(input_price_per_1k, output_price_per_1k)
    role_ids = resolve_role_ids(conn, org_id, visible_roles) if visible_roles else []
    model_id = f"model_{uuid.uuid4().hex}"
    try:
        conn.execute(
            """
            INSERT INTO models (
                id, org_id, name, display_name, provider, upstream_url, upstream_model,
                input_price_per_1k, output_price_per_1k, kind, created_by
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                model_id, org_id, name, display_name, provider, upstream_url, upstream_model,
                price_in, price_out, kind, created_by,
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"model name already exists in this organization: {name}") from exc
    for role_id in role_ids:
        conn.execute(
            "INSERT OR IGNORE INTO model_roles (model_id, role_id) VALUES (?, ?)",
            (model_id, role_id),
        )
    return model_id


def list_models(conn: sqlite3.Connection, org_id: str) -> list[ModelEntry]:
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM models WHERE org_id = ? ORDER BY name",
        (org_id,),
    ).fetchall()
    return _with_roles(conn, [_row_to_entry(row) for row in rows])


def list_active_models(conn: sqlite3.Connection, org_id: str) -> list[ModelEntry]:
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM models WHERE org_id = ? AND status = 'active' ORDER BY name",
        (org_id,),
    ).fetchall()
    return _with_roles(conn, [_row_to_entry(row) for row in rows])


def resolve_active_model(
    conn: sqlite3.Connection, org_id: str, name: str
) -> ModelEntry | None:
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM models WHERE org_id = ? AND name = ? AND status = 'active'",
        (org_id, name),
    ).fetchone()
    if row is None:
        return None
    return _with_roles(conn, [_row_to_entry(row)])[0]


def get_model(conn: sqlite3.Connection, org_id: str, model_id: str) -> ModelEntry | None:
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM models WHERE org_id = ? AND id = ?",
        (org_id, model_id),
    ).fetchone()
    if row is None:
        return None
    return _with_roles(conn, [_row_to_entry(row)])[0]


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
    kind: str | None = None,
) -> bool:
    """Change routing/display fields of an org's entry; False when absent."""

    updates: list[str] = []
    params: list[str] = []
    if kind is not None:
        updates.append("kind = ?")
        params.append(_validate_kind(kind))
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


def set_model_visible_roles(
    conn: sqlite3.Connection, *, org_id: str, model_id: str, roles: Sequence[str]
) -> bool:
    """Replace the role allow-list of an org's model; empty = whole organization."""

    if get_model(conn, org_id, model_id) is None:
        return False
    role_ids = resolve_role_ids(conn, org_id, roles)
    conn.execute("DELETE FROM model_roles WHERE model_id = ?", (model_id,))
    for role_id in role_ids:
        conn.execute(
            "INSERT OR IGNORE INTO model_roles (model_id, role_id) VALUES (?, ?)",
            (model_id, role_id),
        )
    conn.execute(
        "UPDATE models SET updated_at = CURRENT_TIMESTAMP WHERE id = ? AND org_id = ?",
        (model_id, org_id),
    )
    return True


def set_model_pricing(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    model_id: str,
    input_price_per_1k: float | None,
    output_price_per_1k: float | None,
) -> bool:
    """Set or clear (both None) an org's own per-1k-token prices; False when absent."""

    price_in, price_out = _validate_prices(input_price_per_1k, output_price_per_1k)
    cursor = conn.execute(
        """
        UPDATE models
        SET input_price_per_1k = ?, output_price_per_1k = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND org_id = ?
        """,
        (price_in, price_out, model_id, org_id),
    )
    return cursor.rowcount > 0


def user_role_ids(conn: sqlite3.Connection, principal_id: str) -> set[str]:
    """Role ids of a user or service account (visibility checks for both principals)."""

    rows = conn.execute(
        """
        SELECT role_id FROM user_roles WHERE user_id = ?
        UNION
        SELECT role_id FROM service_account_roles WHERE service_account_id = ?
        """,
        (principal_id, principal_id),
    ).fetchall()
    return {row[0] for row in rows}


def is_visible_to(entry: ModelEntry, role_ids: set[str]) -> bool:
    """An entry without role rows is visible to the whole org; otherwise one role must match."""

    return not entry.visible_roles or bool(set(entry.visible_roles) & role_ids)


__all__ = [
    "MODEL_KINDS",
    "STATUSES",
    "ModelEntry",
    "create_model",
    "get_model",
    "is_visible_to",
    "list_active_models",
    "list_models",
    "resolve_active_model",
    "resolve_role_ids",
    "set_model_pricing",
    "set_model_status",
    "set_model_visible_roles",
    "update_model",
    "user_role_ids",
]
