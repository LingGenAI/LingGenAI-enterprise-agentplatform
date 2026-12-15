"""Push relay for task cards and audit events (R11.5).

Payload is deliberately minimal (id/kind/summary/created_at) — no message
bodies, secrets or license data ever leave via push. Delivery to a sender is
best-effort and fail-open: a push failure never blocks the approval/audit write
that produced the card; devices still pull on wake. No cloud-inference or
video-call capability is implied anywhere in this model.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable

from .devices import enqueue_task

logger = logging.getLogger(__name__)

#: External push channel (APNs/FCM/vendor webhook adapter), injected by deployment.
PushSender = Callable[[str, dict], None]

_ALLOWED_FIELDS = ("id", "kind", "ref_id", "summary", "created_at")


def build_push_payload(task: dict) -> dict:
    """Whitelist-only card payload: anything not explicitly allowed is dropped."""

    return {field: task.get(field) for field in _ALLOWED_FIELDS if field in task}


def deliver_task_cards(
    conn: sqlite3.Connection,
    *,
    user_id: str,
    kind: str,
    ref_id: str | None,
    summary: str,
    sender: PushSender | None = None,
) -> int:
    """Queue cards for the user's devices, then best-effort push each card.

    Returns the number of devices the card was queued for. With no sender the
    pull model alone applies (PWA/IM wake + fetch).
    """

    count = enqueue_task(conn, user_id=user_id, kind=kind, ref_id=ref_id, summary=summary)
    if sender is None or count == 0:
        return count
    devices = conn.execute(
        "SELECT id FROM devices WHERE user_id = ? AND status = 'active'", (user_id,)
    ).fetchall()
    for (device_id,) in devices:
        try:
            sender(device_id, {"kind": kind, "ref_id": ref_id, "summary": summary})
        except Exception:
            # Push is a wake-up hint only; the stored card remains the source of truth.
            logger.exception("push relay failed for device %s", device_id)
    return count


__all__ = ["PushSender", "build_push_payload", "deliver_task_cards"]
