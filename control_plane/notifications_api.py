"""In-app notification routes (W13): the recipient's own inbox.

Login is enough — a member may only ever see and mark their own
notifications, scoped to their organization. No admin surface here: the
console reaches the same signals through the audit trail.
"""

from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException

from .config import ControlPlaneConfig
from .database import Database
from .http_common import authenticated_user
from .notifications import list_notifications, mark_notification_read, unread_count

__all__ = ["register_notification_routes"]


def register_notification_routes(
    application: FastAPI,
    database: Database,
    settings: ControlPlaneConfig,
) -> None:
    del settings  # notifications live in the database, per organization

    @application.get("/notifications")
    def list_notifications_api(
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            rows = list_notifications(
                conn, recipient_id=actor[1], org_id=actor[5]
            )
            return {
                "notifications": rows,
                "unread": unread_count(conn, recipient_id=actor[1], org_id=actor[5]),
            }

    @application.post("/notifications/{notification_id}/read")
    def mark_read_api(
        notification_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            if not mark_notification_read(
                conn, notification_id=notification_id, recipient_id=actor[1]
            ):
                # Someone else's notification (or already read): not yours to flip.
                raise HTTPException(status_code=404, detail="notification not found")
            return {"read": True}
