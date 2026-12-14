"""Usage metering: idempotent detail records with source honesty (R5.2, R5.7).

``request_id`` is unique, so a retried upstream call never double-counts. When
the provider omits usage, the record is written with ``usage_source=estimated``
and ``estimated=1`` instead of presenting guessed tokens as exact billing data.
Daily aggregation and report rollups build on this table in the reports task.
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(frozen=True, slots=True)
class UsageSummary:
    input_tokens: int
    output_tokens: int
    tool_calls: int
    usage_source: str
    estimated: bool


def extract_usage(response: dict) -> UsageSummary:
    """Read an OpenAI-compatible response; mark anything not provider-reported."""

    usage = response.get("usage")
    if isinstance(usage, dict) and "prompt_tokens" in usage and "completion_tokens" in usage:
        source, estimated = "provider", False
        input_tokens = int(usage.get("prompt_tokens") or 0)
        output_tokens = int(usage.get("completion_tokens") or 0)
    else:
        source, estimated = "estimated", True
        input_tokens = output_tokens = 0
    tool_calls = 0
    for choice in response.get("choices") or []:
        message = choice.get("message") or {}
        tool_calls += len(message.get("tool_calls") or [])
    return UsageSummary(input_tokens, output_tokens, tool_calls, source, estimated)


def record_usage(
    conn: sqlite3.Connection,
    *,
    request_id: str,
    org_id: str,
    user_id: str,
    model: str,
    summary: UsageSummary,
    credential_id: str | None = None,
    ts: datetime | None = None,
) -> bool:
    """Insert detail + daily rollup atomically. False for a duplicate request_id."""

    moment = ts or datetime.now(UTC)
    cursor = conn.execute(
        """
        INSERT OR IGNORE INTO usage_records (
            id, ts, org_id, user_id, model, input_tokens, output_tokens,
            requests, tool_calls, request_id, usage_source, estimated, credential_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)
        """,
        (
            f"usage_{uuid.uuid4().hex}",
            moment.isoformat(),
            org_id,
            user_id,
            model,
            summary.input_tokens,
            summary.output_tokens,
            summary.tool_calls,
            request_id,
            summary.usage_source,
            int(summary.estimated),
            credential_id,
        ),
    )
    if cursor.rowcount == 0:
        return False
    conn.execute(
        """
        INSERT INTO usage_daily (
            org_id, user_id, model, day, input_tokens, output_tokens, requests, tool_calls
        ) VALUES (?, ?, ?, ?, ?, ?, 1, ?)
        ON CONFLICT (org_id, user_id, model, day) DO UPDATE SET
            input_tokens = input_tokens + excluded.input_tokens,
            output_tokens = output_tokens + excluded.output_tokens,
            requests = requests + 1,
            tool_calls = tool_calls + excluded.tool_calls
        """,
        (
            org_id,
            user_id,
            model,
            moment.date().isoformat(),
            summary.input_tokens,
            summary.output_tokens,
            summary.tool_calls,
        ),
    )
    return True


__all__ = ["UsageSummary", "extract_usage", "record_usage"]
