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
from datetime import UTC, datetime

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


@dataclass(frozen=True, slots=True)
class PeriodDecision:
    """A day/month limit already reached: block, or degrade to a cheaper model."""

    action: str
    scope: str
    scope_id: str
    period: str
    limit: int
    current: int
    degrade_model: str | None = None
    usage_url: str = "/usage"


def _period_policies(conn: sqlite3.Connection, user_id: str) -> list[tuple]:
    return conn.execute(
        """
        SELECT p.scope, p.scope_id, p.period, p.token_limit, p.request_limit,
               p.overflow_action, p.degrade_model
        FROM quota_policies p
        WHERE p.period IN ('day', 'month')
          AND (p.token_limit IS NOT NULL OR p.request_limit IS NOT NULL)
          AND (
            (p.scope = 'org' AND p.scope_id = (SELECT org_id FROM users WHERE id = ?))
            OR (p.scope = 'user' AND p.scope_id = ?)
            OR (p.scope = 'role' AND p.scope_id IN (
                SELECT role_id FROM user_roles WHERE user_id = ?
            ))
          )
        """,
        (user_id, user_id, user_id),
    ).fetchall()


def _period_usage(
    conn: sqlite3.Connection,
    scope: str,
    scope_id: str,
    period: str,
    now: datetime,
) -> tuple[int, int]:
    """(tokens, requests) summed over the daily rollups for the scope/period."""

    if period == "day":
        day_filter = "day = ?"
        boundary = now.date().isoformat()
    else:
        day_filter = "day >= ?"
        boundary = now.date().replace(day=1).isoformat()
    if scope == "org":
        scope_filter = "org_id = ?"
    elif scope == "user":
        scope_filter = "user_id = ?"
    else:
        scope_filter = (
            "user_id IN (SELECT user_id FROM user_roles WHERE role_id = ?)"
        )
    row = conn.execute(
        f"""
        SELECT COALESCE(SUM(input_tokens + output_tokens), 0), COALESCE(SUM(requests), 0)
        FROM usage_daily WHERE {scope_filter} AND {day_filter}
        """,
        (scope_id, boundary),
    ).fetchone()
    return int(row[0]), int(row[1])


def check_period_quota(
    conn: sqlite3.Connection,
    user_id: str,
    *,
    now: datetime | None = None,
) -> PeriodDecision | None:
    """Strictest violated day/month limit. Block outranks degrade (R5.3, R5.4)."""

    moment = now or datetime.now(UTC)
    violations: list[PeriodDecision] = []
    for scope, scope_id, period, token_limit, request_limit, action, degrade in _period_policies(
        conn, user_id
    ):
        tokens, requests = _period_usage(conn, scope, scope_id, period, moment)
        for limit, current in ((token_limit, tokens), (request_limit, requests)):
            if limit is not None and current >= limit:
                violations.append(
                    PeriodDecision(action, scope, scope_id, period, limit, current, degrade)
                )
    if not violations:
        return None
    blocking = [item for item in violations if item.action == "block"]
    return min(blocking or violations, key=lambda item: item.limit)


def quota_status(conn: sqlite3.Connection, user_id: str, *, now: datetime | None = None) -> dict:
    """Everything the user console needs: applicable policies + live counters."""

    moment = now or datetime.now(UTC)
    rows = conn.execute(
        """
        SELECT p.scope, p.scope_id, p.period, p.token_limit, p.request_limit,
               p.concurrency_limit, p.overflow_action, p.degrade_model
        FROM quota_policies p
        WHERE
            (p.scope = 'org' AND p.scope_id = (SELECT org_id FROM users WHERE id = ?))
            OR (p.scope = 'user' AND p.scope_id = ?)
            OR (p.scope = 'role' AND p.scope_id IN (
                SELECT role_id FROM user_roles WHERE user_id = ?
            ))
        ORDER BY p.scope, p.period
        """,
        (user_id, user_id, user_id),
    ).fetchall()
    policies = []
    for scope, scope_id, period, token_limit, request_limit, conc, action, degrade in rows:
        entry = {
            "scope": scope,
            "scope_id": scope_id,
            "period": period,
            "token_limit": token_limit,
            "request_limit": request_limit,
            "concurrency_limit": conc,
            "overflow_action": action,
            "degrade_model": degrade,
        }
        if period in ("day", "month"):
            tokens, requests = _period_usage(conn, scope, scope_id, period, moment)
            entry["current_tokens"] = tokens
            entry["current_requests"] = requests
        if conc is not None:
            entry["current_concurrency"] = _current_usage(conn, scope, scope_id)
        policies.append(entry)
    day_tokens, day_requests = _period_usage(conn, "user", user_id, "day", moment)
    month_tokens, month_requests = _period_usage(conn, "user", user_id, "month", moment)
    return {
        "policies": policies,
        "today": {"tokens": day_tokens, "requests": day_requests},
        "month": {"tokens": month_tokens, "requests": month_requests},
    }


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
    "PeriodDecision",
    "QuotaRefusal",
    "begin_request",
    "check_concurrency",
    "check_period_quota",
    "clear_inflight",
    "end_request",
    "quota_status",
    "upsert_policy",
]
