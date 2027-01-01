"""In-app governance notifications (A2-2 closing the loop, W13).

The inactivity sweep already writes its warning/suspension events to the
audit chain; these rows make the same signal land where a human will look —
the recipient's inbox. Delivery targets the agent's owner plus everyone in
the org holding ``agents.manage`` (deduplicated). Notifications themselves
are operational mail, not governance events: the triggering audit event is
already on the hash chain, so these rows never enter it.

Write helpers run on the caller's connection without committing.
"""

from __future__ import annotations

import json
import sqlite3
import uuid

from .audit import record_event

#: A delivery refusal safe to surface to the client (W32 broadcasts).
class NotificationError(Exception):
    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


_NOTIFICATION_COLUMNS = (
    "id, org_id, recipient_id, kind, agent_id, title, detail_json, "
    "created_at, read_at"
)


def notify(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    recipient_id: str,
    kind: str,
    title: str,
    detail: dict | None = None,
    agent_id: str | None = None,
) -> str:
    """Insert one notification row for one recipient."""

    notification_id = f"note_{uuid.uuid4().hex}"
    conn.execute(
        """
        INSERT INTO notifications
            (id, org_id, recipient_id, kind, agent_id, title, detail_json)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            notification_id,
            org_id,
            recipient_id,
            kind,
            agent_id,
            title,
            json.dumps(detail or {}, ensure_ascii=False, sort_keys=True),
        ),
    )
    return notification_id


#: W32: an org-wide announcement title has to stay a subject line, not an essay.
MAX_ANNOUNCEMENT_TITLE = 200


def broadcast_notification(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    actor_id: str,
    title: str,
    detail: dict | None = None,
) -> list[str]:
    """Deliver one announcement to every ACTIVE user of the org (W32).

    The sender receives their own announcement — same inbox, same read
    marker. Disabled accounts are skipped: a locked-out principal has no
    working session to read it with. The audit row carries the reach.
    """

    clean_title = title.strip() if isinstance(title, str) else ""
    if not clean_title:
        raise NotificationError("announcement title must not be empty")
    if len(clean_title) > MAX_ANNOUNCEMENT_TITLE:
        raise NotificationError(
            f"announcement title must be at most {MAX_ANNOUNCEMENT_TITLE} characters"
        )
    recipients = [
        row[0]
        for row in conn.execute(
            "SELECT id FROM users WHERE org_id = ? AND status = 'active' "
            "ORDER BY created_at, id",
            (org_id,),
        ).fetchall()
    ]
    for recipient_id in recipients:
        notify(
            conn,
            org_id=org_id,
            recipient_id=recipient_id,
            kind="announcement",
            title=clean_title,
            detail=detail,
        )
    record_event(
        conn,
        action="announcement.sent",
        actor_id=actor_id,
        org_id=org_id,
        target=org_id,
        detail={"title": clean_title, "recipients": len(recipients)},
        initiator_type="user",
        initiator_id=actor_id,
    )
    return recipients


def notify_agent_governance(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    agent_id: str,
    owner_id: str,
    kind: str,
    title: str,
    detail: dict | None = None,
) -> list[str]:
    """Deliver one governance notification to owner + org agents.managers.

    Recipients are deduplicated (the owner may also be a manager) and always
    include the owner, even without the permission.
    """

    managers = {
        row[0]
        for row in conn.execute(
            """
            SELECT DISTINCT ur.user_id
            FROM user_roles ur
            JOIN roles r ON r.id = ur.role_id
            JOIN role_permissions rp ON rp.role_id = r.id
            WHERE rp.permission_code = 'agents.manage'
              AND (r.org_id = ? OR (r.org_id IS NULL AND r.builtin = 1))
            """,
            (org_id,),
        ).fetchall()
    }
    recipients = managers | {owner_id}
    return [
        notify(
            conn,
            org_id=org_id,
            recipient_id=recipient,
            kind=kind,
            title=title,
            detail=detail,
            agent_id=agent_id,
        )
        for recipient in sorted(recipients)
    ]


def _row_to_notification(row: tuple) -> dict:
    keys = (
        "id",
        "org_id",
        "recipient_id",
        "kind",
        "agent_id",
        "title",
        "detail",
        "created_at",
        "read_at",
    )
    view = dict(zip(keys, row, strict=True))
    view["detail"] = json.loads(view["detail"] or "{}")
    return view


def list_notifications(
    conn: sqlite3.Connection,
    *,
    recipient_id: str,
    org_id: str,
    limit: int = 100,
) -> list[dict]:
    """One recipient's notifications, unread first (then newest first)."""

    rows = conn.execute(
        f"SELECT {_NOTIFICATION_COLUMNS} FROM notifications "
        "WHERE recipient_id = ? AND org_id = ? "
        "ORDER BY (read_at IS NULL) DESC, created_at DESC, rowid DESC LIMIT ?",
        (recipient_id, org_id, limit),
    ).fetchall()
    return [_row_to_notification(row) for row in rows]


def unread_count(conn: sqlite3.Connection, *, recipient_id: str, org_id: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) FROM notifications "
        "WHERE recipient_id = ? AND org_id = ? AND read_at IS NULL",
        (recipient_id, org_id),
    ).fetchone()
    return int(row[0])


def mark_notification_read(
    conn: sqlite3.Connection, *, notification_id: str, recipient_id: str
) -> bool:
    """Only the recipient may mark their own notification read."""

    cursor = conn.execute(
        """
        UPDATE notifications SET read_at = CURRENT_TIMESTAMP
        WHERE id = ? AND recipient_id = ? AND read_at IS NULL
        """,
        (notification_id, recipient_id),
    )
    return cursor.rowcount > 0


__all__ = [
    "MAX_ANNOUNCEMENT_TITLE",
    "NotificationError",
    "broadcast_notification",
    "list_notifications",
    "mark_notification_read",
    "notify",
    "notify_agent_governance",
    "unread_count",
]
