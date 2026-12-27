"""Device Access: pairing codes, device tokens, and task pull (R11.4).

Model is explicitly push-wake + task-fetch, never background-resident execution.
Pairing codes are single-use and expire in 10 minutes; device tokens and codes
are stored only as SHA-256 digests. Task cards carry a kind/reference/summary —
no secrets or message bodies.
"""

from __future__ import annotations

import secrets
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from . import client_versions
from .audit import record_event
from .security import token_digest

_PAIRING_TTL = timedelta(minutes=10)


class DeviceError(Exception):
    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class PairingSession:
    code: str
    expires_at: str


def _now() -> datetime:
    return datetime.now(UTC)


def create_pairing_code(conn: sqlite3.Connection, user_id: str) -> PairingSession:
    """Logged-in user requests a one-time pairing code for a new device."""

    code = f"{secrets.randbelow(1_000_000):06d}"
    expires = _now() + _PAIRING_TTL
    conn.execute("DELETE FROM device_pairing_codes WHERE user_id = ?", (user_id,))
    conn.execute(
        "INSERT INTO device_pairing_codes (user_id, code_hash, expires_at) VALUES (?, ?, ?)",
        (user_id, token_digest(code), expires.isoformat()),
    )
    return PairingSession(code, expires.isoformat())


def pair_device(
    conn: sqlite3.Connection,
    *,
    code: str,
    name: str,
    platform: str,
) -> tuple[str, str]:
    """Exchange a valid code for (device_id, device_token). One use only."""

    row = conn.execute(
        "SELECT user_id, expires_at FROM device_pairing_codes WHERE code_hash = ?",
        (token_digest(code),),
    ).fetchone()
    if row is None:
        raise DeviceError("配对码无效", status_code=403)
    conn.execute("DELETE FROM device_pairing_codes WHERE code_hash = ?", (token_digest(code),))
    if datetime.fromisoformat(row[1]) <= _now():
        raise DeviceError("配对码已过期", status_code=410)
    user_id = row[0]
    org_id = conn.execute("SELECT org_id FROM users WHERE id = ?", (user_id,)).fetchone()[0]
    device_id = f"dev_{uuid.uuid4().hex}"
    token = secrets.token_urlsafe(32)
    conn.execute(
        """
        INSERT INTO devices (id, user_id, org_id, name, platform, token_hash, paired_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (device_id, user_id, org_id, name, platform, token_digest(token), _now().isoformat()),
    )
    record_event(
        conn, action="device.paired", actor_id=user_id, org_id=org_id,
        target=device_id, detail={"platform": platform},
    )
    return device_id, token


def device_for_token(conn: sqlite3.Connection, token: str) -> tuple:
    """Resolve an active device by its bearer token and bump ``last_seen_at``."""

    row = conn.execute(
        "SELECT id, user_id, org_id, status FROM devices WHERE token_hash = ?",
        (token_digest(token),),
    ).fetchone()
    if row is None or row[3] != "active":
        raise DeviceError("设备不存在或已撤销", status_code=401)
    conn.execute("UPDATE devices SET last_seen_at = ? WHERE id = ?", (_now().isoformat(), row[0]))
    return row


def list_devices(conn: sqlite3.Connection, user_id: str) -> list[tuple]:
    return conn.execute(
        "SELECT id, name, platform, status, paired_at, last_seen_at FROM devices WHERE user_id = ?",
        (user_id,),
    ).fetchall()


def revoke_device(conn: sqlite3.Connection, user_id: str, device_id: str) -> None:
    cursor = conn.execute(
        "UPDATE devices SET status = 'revoked' WHERE id = ? AND user_id = ?",
        (device_id, user_id),
    )
    if cursor.rowcount == 0:
        raise DeviceError("设备不存在", status_code=404)
    conn.execute("DELETE FROM device_tasks WHERE device_id = ?", (device_id,))
    record_event(conn, action="device.revoked", actor_id=user_id, target=device_id)


def enqueue_task(
    conn: sqlite3.Connection,
    *,
    user_id: str,
    kind: str,
    ref_id: str | None,
    summary: str,
) -> int:
    """Queue a task card for every active device of the user. Returns count."""

    devices = conn.execute(
        "SELECT id FROM devices WHERE user_id = ? AND status = 'active'",
        (user_id,),
    ).fetchall()
    for (device_id,) in devices:
        conn.execute(
            "INSERT INTO device_tasks (id, device_id, kind, ref_id, summary) VALUES (?, ?, ?, ?, ?)",
            (f"dt_{uuid.uuid4().hex}", device_id, kind, ref_id, summary),
        )
    return len(devices)


def fetch_tasks(conn: sqlite3.Connection, token: str) -> list[dict]:
    """Device pulls its pending cards; they are marked delivered atomically.

    Refused with 403 while the device's reported client version is below the
    org's minimum supported version (B6 gate); a device that never reported a
    version is not blocked.
    """

    device = device_for_token(conn, token)
    gate = client_versions.version_gate_error(conn, org_id=device[2], device_id=device[0])
    if gate is not None:
        raise DeviceError(gate, status_code=403)
    rows = conn.execute(
        "SELECT id, kind, ref_id, summary, created_at FROM device_tasks "
        "WHERE device_id = ? AND status = 'pending' ORDER BY created_at",
        (device[0],),
    ).fetchall()
    now = _now().isoformat()
    conn.execute(
        "UPDATE device_tasks SET status = 'delivered', delivered_at = ? WHERE device_id = ? AND status = 'pending'",
        (now, device[0]),
    )
    return [
        {"id": row[0], "kind": row[1], "ref_id": row[2], "summary": row[3], "created_at": row[4]}
        for row in rows
    ]


__all__ = [
    "DeviceError",
    "PairingSession",
    "create_pairing_code",
    "device_for_token",
    "enqueue_task",
    "fetch_tasks",
    "list_devices",
    "pair_device",
    "revoke_device",
]
