"""Usage and billing reports over daily rollups, with CSV export (R5.5).

Dimensions: organization, team, user, model — over the daily rollups — plus
``agent`` and ``cost_center`` (A2-3/A2-4), which aggregate the usage detail
rows that carry an ``agent_id`` (W6 gateway metering) joined against the
agent registry, so agent-side billing covers exactly the delegated/machine
traffic. Amounts prefer the org's own model-catalog prices
(``models.input_price_per_1k`` / ``output_price_per_1k``) when set, else
operator-set ``model_rates``; models without a rate are listed in
``unrated_models`` instead of being silently priced at zero. Estimated usage
is reported separately in the summary meta so it is never blended into exact
billing figures. No payment gateway is involved in V1.
"""

from __future__ import annotations

import csv
import io
import sqlite3
from dataclasses import dataclass, field
from datetime import date

_SCOPES = ("org", "team", "user", "model", "agent", "cost_center")

#: Detail-row dimensions (usage_records.agent_id, joined to the registry).
_DETAIL_SCOPES = ("agent", "cost_center")


@dataclass(frozen=True, slots=True)
class ReportRow:
    key: str
    label: str
    input_tokens: int
    output_tokens: int
    requests: int
    tool_calls: int
    cost: float | None


@dataclass(frozen=True, slots=True)
class UsageReport:
    scope: str
    start: str
    end: str
    rows: list[ReportRow]
    unrated_models: list[str] = field(default_factory=list)
    estimated_tokens: int = 0
    estimated_requests: int = 0
    currency: str = "USD"


def set_model_rate(
    conn: sqlite3.Connection,
    *,
    model: str,
    input_price_per_1k: float,
    output_price_per_1k: float,
    currency: str = "USD",
) -> None:
    if input_price_per_1k < 0 or output_price_per_1k < 0:
        raise ValueError("rates must be non-negative")
    conn.execute(
        """
        INSERT INTO model_rates (model, input_price_per_1k, output_price_per_1k, currency)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (model) DO UPDATE SET
            input_price_per_1k = excluded.input_price_per_1k,
            output_price_per_1k = excluded.output_price_per_1k,
            currency = excluded.currency
        """,
        (model, input_price_per_1k, output_price_per_1k, currency),
    )


def _scope_sql(scope: str) -> tuple[str, str]:
    """(select expression with label, group key) for each report dimension."""

    if scope == "org":
        return "d.org_id", "d.org_id"
    if scope == "user":
        return "d.user_id", "d.user_id"
    if scope == "model":
        return "d.model", "d.model"
    return "COALESCE(u.team_id, '')", "COALESCE(u.team_id, '')"


def _detail_scope_sql(scope: str) -> str:
    """Group key over usage detail rows joined to the agent registry."""

    if scope == "agent":
        return "m.agent_id"
    return "COALESCE(a.cost_center, '')"


def _validate_range(start: str, end: str) -> None:
    start_day, end_day = date.fromisoformat(start), date.fromisoformat(end)
    if start_day > end_day:
        raise ValueError("start must not be after end")


def usage_report(
    conn: sqlite3.Connection,
    *,
    scope: str,
    start: str,
    end: str,
    org_id: str | None = None,
    user_id: str | None = None,
) -> UsageReport:
    if scope not in _SCOPES:
        raise ValueError(f"scope must be one of {_SCOPES}")
    _validate_range(start, end)
    if scope in _DETAIL_SCOPES:
        return _detail_usage_report(
            conn, scope=scope, start=start, end=end, org_id=org_id
        )
    key_sql, group_sql = _scope_sql(scope)
    filters = ["d.day BETWEEN ? AND ?"]
    params: list[str] = [start, end]
    if org_id is not None:
        filters.append("d.org_id = ?")
        params.append(org_id)
    if user_id is not None:
        filters.append("d.user_id = ?")
        params.append(user_id)
    where = " AND ".join(filters)
    rows = conn.execute(
        f"""
        SELECT {key_sql} AS key,
               SUM(d.input_tokens), SUM(d.output_tokens), SUM(d.requests), SUM(d.tool_calls),
               SUM(CASE WHEN COALESCE(c.input_price_per_1k, r.input_price_per_1k) IS NOT NULL
                        THEN (d.input_tokens * COALESCE(c.input_price_per_1k, r.input_price_per_1k)
                              + d.output_tokens * COALESCE(c.output_price_per_1k, r.output_price_per_1k)) / 1000.0
                        ELSE 0 END),
               COUNT(DISTINCT CASE WHEN COALESCE(c.input_price_per_1k, r.input_price_per_1k) IS NULL
                                   THEN d.model END)
        FROM usage_daily d
        LEFT JOIN users u ON u.id = d.user_id
        LEFT JOIN model_rates r ON r.model = d.model
        LEFT JOIN models c ON c.org_id = d.org_id AND c.name = d.model
        WHERE {where}
        GROUP BY {group_sql}
        ORDER BY key
        """,
        params,
    ).fetchall()
    unrated = [
        row[0]
        for row in conn.execute(
            f"""
            SELECT DISTINCT d.model FROM usage_daily d
            LEFT JOIN model_rates r ON r.model = d.model
            LEFT JOIN models c ON c.org_id = d.org_id AND c.name = d.model
            WHERE {where} AND COALESCE(c.input_price_per_1k, r.input_price_per_1k) IS NULL
            """,
            params,
        ).fetchall()
    ]
    estimated = conn.execute(
        """
        SELECT COALESCE(SUM(m.input_tokens + m.output_tokens), 0), COALESCE(SUM(m.requests), 0)
        FROM usage_records m
        WHERE m.estimated = 1 AND substr(m.ts, 1, 10) BETWEEN ? AND ?
          AND (? IS NULL OR m.org_id = ?) AND (? IS NULL OR m.user_id = ?)
        """,
        (start, end, org_id, org_id, user_id, user_id),
    ).fetchone()
    report_rows = [
        ReportRow(
            key=row[0],
            label=_label_for(conn, scope, row[0]),
            input_tokens=int(row[1]),
            output_tokens=int(row[2]),
            requests=int(row[3]),
            tool_calls=int(row[4]),
            cost=None if row[6] else round(float(row[5] or 0), 4),
        )
        for row in rows
    ]
    return UsageReport(
        scope=scope,
        start=start,
        end=end,
        rows=report_rows,
        unrated_models=sorted(unrated),
        estimated_tokens=int(estimated[0]),
        estimated_requests=int(estimated[1]),
    )


def _detail_usage_report(
    conn: sqlite3.Connection,
    *,
    scope: str,
    start: str,
    end: str,
    org_id: str | None = None,
) -> UsageReport:
    """Agent-side billing over usage detail rows that carry an agent_id."""

    group_sql = _detail_scope_sql(scope)
    filters = ["substr(m.ts, 1, 10) BETWEEN ? AND ?", "m.agent_id IS NOT NULL"]
    params: list[str] = [start, end]
    if org_id is not None:
        filters.append("a.org_id = ?")
        params.append(org_id)
    where = " AND ".join(filters)
    rows = conn.execute(
        f"""
        SELECT {group_sql} AS key,
               SUM(m.input_tokens), SUM(m.output_tokens), SUM(m.requests), SUM(m.tool_calls),
               SUM(CASE WHEN r.model IS NOT NULL
                        THEN (m.input_tokens * r.input_price_per_1k
                              + m.output_tokens * r.output_price_per_1k) / 1000.0
                        ELSE 0 END),
               COUNT(DISTINCT CASE WHEN r.model IS NULL THEN m.model END)
        FROM usage_records m
        JOIN agents a ON a.id = m.agent_id
        LEFT JOIN model_rates r ON r.model = m.model
        WHERE {where}
        GROUP BY {group_sql}
        ORDER BY key
        """,
        params,
    ).fetchall()
    unrated = [
        row[0]
        for row in conn.execute(
            f"""
            SELECT DISTINCT m.model FROM usage_records m
            JOIN agents a ON a.id = m.agent_id
            LEFT JOIN model_rates r ON r.model = m.model
            WHERE {where} AND r.model IS NULL
            """,
            params,
        ).fetchall()
    ]
    report_rows = [
        ReportRow(
            key=row[0],
            label=_label_for(conn, scope, row[0]),
            input_tokens=int(row[1] or 0),
            output_tokens=int(row[2] or 0),
            requests=int(row[3] or 0),
            tool_calls=int(row[4] or 0),
            cost=None if row[6] else round(float(row[5] or 0), 4),
        )
        for row in rows
    ]
    return UsageReport(
        scope=scope,
        start=start,
        end=end,
        rows=report_rows,
        unrated_models=sorted(unrated),
    )


def _label_for(conn: sqlite3.Connection, scope: str, key: str) -> str:
    if not key:
        return "(未设置成本中心)" if scope == "cost_center" else "(未分配部门)"
    if scope == "agent":
        row = conn.execute("SELECT name FROM agents WHERE id = ?", (key,)).fetchone()
        return row[0] if row else key
    table = {"org": "organizations", "team": "teams", "user": "users"}.get(scope)
    if table is None:
        return key
    column = "username" if scope == "user" else "name"
    row = conn.execute(
        f"SELECT {column} FROM {table} WHERE id = ?",
        (key,),
    ).fetchone()
    return row[0] if row else key


def report_csv(report: UsageReport) -> str:
    """Render the rows plus an honest summary trailer as UTF-8 CSV."""

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["scope", "key", "label", "input_tokens", "output_tokens", "requests", "tool_calls", "cost", "currency"]
    )
    for row in report.rows:
        writer.writerow(
            [
                report.scope,
                row.key,
                row.label,
                row.input_tokens,
                row.output_tokens,
                row.requests,
                row.tool_calls,
                "" if row.cost is None else row.cost,
                report.currency if row.cost is not None else "",
            ]
        )
    writer.writerow(["estimated_tokens", report.estimated_tokens])
    writer.writerow(["estimated_requests", report.estimated_requests])
    writer.writerow(["unrated_models", ",".join(report.unrated_models)])
    return buffer.getvalue()


__all__ = [
    "ReportRow",
    "UsageReport",
    "report_csv",
    "set_model_rate",
    "usage_report",
]
