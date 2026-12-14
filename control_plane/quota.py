"""Quota policies and the in-flight gate used by the quota-proxy (R5.1, R5.3).

Policies attach to an org, a role, or a user. Concurrency is enforced here by
counting live ``inflight_requests`` rows per scope and refusing the request when
the strictest applicable limit is reached. Period token/request accounting and
degradation are layered on by the metering task; this module owns the shared
policy store and the begin/end occupancy lifecycle so there is exactly one gate.
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass

_SCOPES = ("org", "role", "user")
_PERIODS = ("day", "month", "concurrent")
_OVERFLOW_ACTIONS = ("block", "degrade")


@dataclass(frozen=True, slots=True)
class QuotaRefusal:
    """A rejected admission: which scope's limit, and where to see usage."""

    scope: str
    scope_id: str
    limit: int
    current: int
    usage_url: str = "/usage"


def upsert_policy(
    conn: sqlite3.Connection,
    *,
    scope: str,
    scope_id: str,
    period: str,
    token_limit: int | None = None,
    request_limit: int | None = None,
    concurrency_limit: int | None = None,
    overflow_action: str = "block",
    degrade_model: str | None = None,
) -> str:
    if scope not in _SCOPES:
        raise ValueError(f"scope must be one of {_SCOPES}")
    if period not in _PERIODS:
        raise ValueError(f"period must be one of {_PERIODS}")
    if overflow_action not in _OVERFLOW_ACTIONS:
        raise ValueError(f"overflow_action must be one of {_OVERFLOW_ACTIONS}")
    if overflow_action == "degrade" and not degrade_model:
        raise ValueError("degrade action requires a degrade_model")
    for name, value in (
        ("token_limit", token_limit),
        ("request_limit", request_limit),
        ("concurrency_limit", concurrency_limit),
    ):
        if value is not None and (isinstance(value, bool) or value <= 0):
            raise ValueError(f"{name} must be a positive integer")
    policy_id = f"quota_{uuid.uuid4().hex}"
    conn.execute(
        """
        INSERT INTO quota_policies (
            id, scope, scope_id, period, token_limit, request_limit,
            concurrency_limit, overflow_action, degrade_model
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (scope, scope_id, period) DO UPDATE SET
            token_limit = excluded.token_limit,
            request_limit = excluded.request_limit,
            concurrency_limit = excluded.concurrency_limit,
            overflow_action = excluded.overflow_action,
            degrade_model = excluded.degrade_model
        """,
        (
            policy_id,
            scope,
            scope_id,
            period,
            token_limit,
            request_limit,
            concurrency_limit,
            overflow_action,
            degrade_model,
        ),
    )
    row = conn.execute(
        "SELECT id FROM quota_policies WHERE scope = ? AND scope_id = ? AND period = ?",
        (scope, scope_id, period),
    ).fetchone()
    return row[0]


def _scoped_policies(conn: sqlite3.Connection, user_id: str) -> list[tuple]:
    """Every policy applying to the user: org-wide, any held role, per-user."""

    return conn.execute(
        """
        SELECT p.scope, p.scope_id, p.concurrency_limit
        FROM quota_policies p
        WHERE p.concurrency_limit IS NOT NULL AND (
            (p.scope = 'org' AND p.scope_id = (SELECT org_id FROM users WHERE id = ?))
            OR (p.scope = 'user' AND p.scope_id = ?)
            OR (p.scope = 'role' AND p.scope_id IN (
                SELECT role_id FROM user_roles WHERE user_id = ?
            ))
        )
        """,
        (user_id, user_id, user_id),
    ).fetchall()


def _current_usage(conn: sqlite3.Connection, scope: str, scope_id: str) -> int:
    if scope == "org":
        query = "SELECT COUNT(*) FROM inflight_requests WHERE org_id = ?"
    elif scope == "user":
        query = "SELECT COUNT(*) FROM inflight_requests WHERE user_id = ?"
    else:
        query = (
            "SELECT COUNT(*) FROM inflight_requests WHERE user_id IN "
            "(SELECT user_id FROM user_roles WHERE role_id = ?)"
        )
    return conn.execute(query, (scope_id,)).fetchone()[0]


def check_concurrency(conn: sqlite3.Connection, user_id: str) -> QuotaRefusal | None:
    """Return the strictest violated limit, or None when admission is allowed."""

    refusal: QuotaRefusal | None = None
    for scope, scope_id, limit in _scoped_policies(conn, user_id):
        current = _current_usage(conn, scope, scope_id)
        if current >= limit and (refusal is None or limit < refusal.limit):
            refusal = QuotaRefusal(scope, scope_id, limit, current)
    return refusal


def begin_request(
    conn: sqlite3.Connection,
    *,
    request_id: str,
    org_id: str,
    user_id: str,
    model: str,
    credential_id: str | None = None,
) -> None:
    """Occupy a slot. Call ``check_concurrency`` first in the same transaction."""

    conn.execute(
        """
        INSERT INTO inflight_requests (request_id, user_id, org_id, model, credential_id)
        VALUES (?, ?, ?, ?, ?)
        """,
        (request_id, user_id, org_id, model, credential_id),
    )


def end_request(conn: sqlite3.Connection, request_id: str) -> None:
    conn.execute("DELETE FROM inflight_requests WHERE request_id = ?", (request_id,))


def clear_inflight(conn: sqlite3.Connection) -> int:
    """Drop stale occupancy at service start: nothing is in flight after a boot."""

    cursor = conn.execute("DELETE FROM inflight_requests")
    return cursor.rowcount


__all__ = [
    "QuotaRefusal",
    "begin_request",
    "check_concurrency",
    "clear_inflight",
    "end_request",
    "upsert_policy",
]
