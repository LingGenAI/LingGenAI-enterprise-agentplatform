"""Append-only audit events with a SHA-256 hash chain (R6.1, R6.2, R6.5).

Each event hashes its canonical field serialization plus the previous event's
hash, so any retro-edit breaks every later link. UPDATE/DELETE are blocked by
triggers (WORM); even if an attacker drops them, ``verify_chain`` still detects
the tamper and reports the first broken event id. Secrets, plaintext passwords
and tokens must never be passed in ``detail``.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

_GENESIS = "0" * 64


@dataclass(frozen=True, slots=True)
class ChainVerification:
    ok: bool
    checked: int
    broken_event_id: str | None = None


def _canonical(event: dict) -> bytes:
    return json.dumps(event, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _event_hash(fields: dict, prev_hash: str) -> str:
    return hashlib.sha256(_canonical(fields) + bytes.fromhex(prev_hash)).hexdigest()


def record_event(
    conn: sqlite3.Connection,
    *,
    action: str,
    actor_id: str | None = None,
    org_id: str | None = None,
    target: str | None = None,
    detail: dict | None = None,
    ts: datetime | None = None,
    initiator_type: str | None = None,
    initiator_id: str | None = None,
    on_behalf_of: str | None = None,
    agent_chain: list[str] | None = None,
    rule_hit: str | None = None,
) -> str:
    """Append one event linked to the current chain head. Caller commits.

    The initiator fields (A1-5) land inside the canonical detail JSON, so the
    hash chain covers them without changing the event shape for callers that
    do not set them.
    """

    if not action:
        raise ValueError("action must not be empty")
    event_id = f"audit_{uuid.uuid4().hex}"
    head = conn.execute(
        "SELECT hash FROM audit_events ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    prev_hash = head[0] if head else _GENESIS
    payload = dict(detail or {})
    for key, value in (
        ("initiator_type", initiator_type),
        ("initiator_id", initiator_id),
        ("on_behalf_of", on_behalf_of),
        ("agent_chain", agent_chain),
        ("rule_hit", rule_hit),
    ):
        if value is not None:
            payload[key] = value
    fields = {
        "id": event_id,
        "ts": (ts or datetime.now(UTC)).isoformat(),
        "actor_id": actor_id,
        "org_id": org_id,
        "action": action,
        "target": target,
        "detail": payload,
    }
    conn.execute(
        """
        INSERT INTO audit_events (id, ts, actor_id, org_id, action, target, detail_json, prev_hash, hash)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_id,
            fields["ts"],
            actor_id,
            org_id,
            action,
            target,
            _canonical(payload).decode("utf-8"),
            prev_hash,
            _event_hash(fields, prev_hash),
        ),
    )
    return event_id


def _row_fields(row: tuple) -> dict:
    return {
        "id": row[0],
        "ts": row[1],
        "actor_id": row[2],
        "org_id": row[3],
        "action": row[4],
        "target": row[5],
        "detail": json.loads(row[6]),
    }


def verify_chain(conn: sqlite3.Connection) -> ChainVerification:
    """Recompute every link in insertion order; report the first broken event."""

    rows = conn.execute(
        "SELECT id, ts, actor_id, org_id, action, target, detail_json, prev_hash, hash "
        "FROM audit_events ORDER BY rowid"
    ).fetchall()
    expected_prev = _GENESIS
    for index, row in enumerate(rows):
        if row[7] != expected_prev or row[8] != _event_hash(_row_fields(row), row[7]):
            return ChainVerification(ok=False, checked=index, broken_event_id=row[0])
        expected_prev = row[8]
    return ChainVerification(ok=True, checked=len(rows))


def search_events(
    conn: sqlite3.Connection,
    *,
    actor_id: str | None = None,
    org_id: str | None = None,
    action: str | None = None,
    start: str | None = None,
    end: str | None = None,
    initiator_type: str | None = None,
    agent_id: str | None = None,
    max_rows: int = 1000,
) -> list[dict]:
    """Time-ordered search with a hard result cap (no unbounded dumps).

    ``initiator_type`` and ``agent_id`` filter inside the canonical detail
    JSON (A1-5); ``agent_id`` matches either the acting agent or the agent on
    whose behalf the event was recorded.
    """

    filters, params = [], []
    for column, value in (("actor_id", actor_id), ("org_id", org_id), ("action", action)):
        if value is not None:
            filters.append(f"{column} = ?")
            params.append(value)
    if start is not None:
        filters.append("ts >= ?")
        params.append(start)
    if end is not None:
        filters.append("ts <= ?")
        params.append(end)
    if initiator_type is not None:
        filters.append("json_extract(detail_json, '$.initiator_type') = ?")
        params.append(initiator_type)
    if agent_id is not None:
        filters.append(
            "(json_extract(detail_json, '$.agent_id') = ? "
            "OR json_extract(detail_json, '$.requester_agent_id') = ? "
            "OR json_extract(detail_json, '$.on_behalf_of') = ?)"
        )
        params.extend((agent_id, agent_id, agent_id))
    where = f"WHERE {' AND '.join(filters)}" if filters else ""
    rows = conn.execute(
        f"""
        SELECT id, ts, actor_id, org_id, action, target, detail_json, hash
        FROM audit_events {where} ORDER BY ts DESC, rowid DESC LIMIT ?
        """,
        (*params, min(max_rows, 10000)),
    ).fetchall()
    return [
        {**_row_fields(row[:7]), "hash": row[7]}
        for row in rows
    ]


def export_events(
    conn: sqlite3.Connection,
    *,
    actor_id: str | None = None,
    org_id: str | None = None,
    action: str | None = None,
    start: str | None = None,
    end: str | None = None,
    max_rows: int = 1000,
) -> list[dict]:
    """Chain-ordered export rows including ``prev_hash``/``hash`` (V1.2 C5).

    Unlike ``search_events`` this walks insertion (chain) order so an exported
    NDJSON stream can be re-verified link by link, and returns the parsed
    ``detail`` object plus both chain fields per row. Same hard result cap.
    """

    filters, params = [], []
    for column, value in (("actor_id", actor_id), ("org_id", org_id), ("action", action)):
        if value is not None:
            filters.append(f"{column} = ?")
            params.append(value)
    if start is not None:
        filters.append("ts >= ?")
        params.append(start)
    if end is not None:
        filters.append("ts <= ?")
        params.append(end)
    where = f"WHERE {' AND '.join(filters)}" if filters else ""
    rows = conn.execute(
        f"""
        SELECT id, ts, actor_id, org_id, action, target, detail_json, prev_hash, hash
        FROM audit_events {where} ORDER BY rowid ASC LIMIT ?
        """,
        (*params, min(max_rows, 10000)),
    ).fetchall()
    return [{**_row_fields(row), "prev_hash": row[7], "hash": row[8]} for row in rows]


def events_csv(events: list[dict]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["id", "ts", "actor_id", "org_id", "action", "target", "detail_json", "hash"])
    for event in events:
        writer.writerow(
            [
                event["id"],
                event["ts"],
                event["actor_id"],
                event["org_id"],
                event["action"],
                event["target"],
                _canonical(event["detail"]).decode("utf-8"),
                event["hash"],
            ]
        )
    return buffer.getvalue()


__all__ = [
    "ChainVerification",
    "events_csv",
    "export_events",
    "record_event",
    "search_events",
    "verify_chain",
]
