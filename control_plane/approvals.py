"""Approval workflow engine (R6.3, R6.4; design §5.3).

A flow binds a trigger (``credential.issue``, ``quota.overflow``,
``tool.high_risk``, ``plugin.install``, ...) to an approver role and a timeout.
Requests are immutable: the approver decides on the ORIGINAL payload and can
never substitute parameters; after approval the original requester executes
exactly that payload once (status ``completed`` prevents replay). Every
transition writes an audit event; the requester-visible status is the
notification channel consumed by the consoles.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .audit import record_event
from .push_relay import deliver_task_cards
from .rbac import user_role_names

_STATUS = ("pending", "approved", "rejected", "cancelled", "expired", "completed")


class ApprovalError(Exception):
    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    id: str
    flow_id: str
    org_id: str
    requester_id: str
    payload: dict
    status: str
    expires_at: str


def define_flow(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    name: str,
    trigger: str,
    approver_role: str,
    timeout_seconds: int = 86400,
) -> str:
    if not trigger or not approver_role:
        raise ValueError("trigger and approver_role must not be empty")
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    flow_id = f"flow_{uuid.uuid4().hex}"
    conn.execute(
        """
        INSERT INTO approval_flows (id, org_id, name, trigger, approver_role, timeout_seconds)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (org_id, trigger) DO UPDATE SET
            name = excluded.name,
            approver_role = excluded.approver_role,
            timeout_seconds = excluded.timeout_seconds
        """,
        (flow_id, org_id, name, trigger, approver_role, timeout_seconds),
    )
    return conn.execute(
        "SELECT id FROM approval_flows WHERE org_id = ? AND trigger = ?",
        (org_id, trigger),
    ).fetchone()[0]


def flow_for_trigger(conn: sqlite3.Connection, org_id: str, trigger: str) -> tuple | None:
    return conn.execute(
        "SELECT id, approver_role, timeout_seconds FROM approval_flows "
        "WHERE org_id = ? AND trigger = ?",
        (org_id, trigger),
    ).fetchone()


def request_approval(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    trigger: str,
    requester_id: str,
    payload: dict,
    now: datetime | None = None,
) -> ApprovalRequest:
    """Open a pending request. Raises when no flow governs this trigger."""

    flow = flow_for_trigger(conn, org_id, trigger)
    if flow is None:
        raise ApprovalError(f"no approval flow for trigger {trigger}", status_code=404)
    request_id = f"appr_{uuid.uuid4().hex}"
    expires_at = (now or datetime.now(UTC)) + timedelta(seconds=flow[2])
    conn.execute(
        """
        INSERT INTO approval_requests (id, flow_id, org_id, requester_id, payload_json, expires_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (request_id, flow[0], org_id, requester_id, json.dumps(payload), expires_at.isoformat()),
    )
    record_event(
        conn,
        action="approval.request",
        actor_id=requester_id,
        org_id=org_id,
        target=request_id,
        detail={"trigger": trigger},
    )
    return get_request(conn, request_id)


def get_request(conn: sqlite3.Connection, request_id: str) -> ApprovalRequest:
    row = conn.execute(
        "SELECT id, flow_id, org_id, requester_id, payload_json, status, expires_at "
        "FROM approval_requests WHERE id = ?",
        (request_id,),
    ).fetchone()
    if row is None:
        raise ApprovalError("approval request not found", status_code=404)
    return ApprovalRequest(row[0], row[1], row[2], row[3], json.loads(row[4]), row[5], row[6])


def _is_expired(request: ApprovalRequest, now: datetime) -> bool:
    expires = datetime.fromisoformat(request.expires_at)
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    return expires <= now


def _require_approver(conn: sqlite3.Connection, request: ApprovalRequest, approver_id: str) -> None:
    flow = conn.execute(
        "SELECT approver_role FROM approval_flows WHERE id = ?",
        (request.flow_id,),
    ).fetchone()
    roles = user_role_names(conn, approver_id)
    # 平台超管兜底可处理任何审批流；其他角色必须精确匹配 flow 的审批角色。
    if flow[0] not in roles and "platform_admin" not in roles:
        raise ApprovalError("approver role required", status_code=403)


def decide(
    conn: sqlite3.Connection,
    request_id: str,
    *,
    approver_id: str,
    approved: bool,
    now: datetime | None = None,
) -> str:
    """Approve/reject the original payload. Parameters can never be replaced."""

    request = get_request(conn, request_id)
    _require_approver(conn, request, approver_id)
    moment = now or datetime.now(UTC)
    if request.status != "pending":
        raise ApprovalError(f"request is {request.status}, not pending", status_code=409)
    if _is_expired(request, moment):
        raise ApprovalError("request has expired", status_code=410)
    status = "approved" if approved else "rejected"
    conn.execute(
        "UPDATE approval_requests SET status = ?, decided_by = ?, decided_at = ? WHERE id = ?",
        (status, approver_id, moment.isoformat(), request_id),
    )
    record_event(
        conn,
        action=f"approval.{status}",
        actor_id=approver_id,
        org_id=request.org_id,
        target=request_id,
    )
    # 通知申请人（R6.4/R11.5）：任务卡片入库，推送唤醒由部署方 sender 扩展。
    deliver_task_cards(
        conn,
        user_id=request.requester_id,
        kind="approval.result",
        ref_id=request_id,
        summary=f"审批{status}",
    )
    return status


def cancel(conn: sqlite3.Connection, request_id: str, *, requester_id: str) -> None:
    request = get_request(conn, request_id)
    if request.requester_id != requester_id:
        raise ApprovalError("only the requester can cancel", status_code=403)
    if request.status != "pending":
        raise ApprovalError(f"request is {request.status}, not pending", status_code=409)
    conn.execute("UPDATE approval_requests SET status = 'cancelled' WHERE id = ?", (request_id,))
    record_event(
        conn, action="approval.cancelled", actor_id=requester_id,
        org_id=request.org_id, target=request_id,
    )


def expire_due(conn: sqlite3.Connection, *, now: datetime | None = None) -> list[str]:
    """Timeout sweep: pending requests past expiry become expired (deny)."""

    moment = (now or datetime.now(UTC)).isoformat()
    rows = conn.execute(
        "SELECT id, org_id, requester_id FROM approval_requests "
        "WHERE status = 'pending' AND expires_at <= ?",
        (moment,),
    ).fetchall()
    for request_id, org_id, requester_id in rows:
        conn.execute("UPDATE approval_requests SET status = 'expired' WHERE id = ?", (request_id,))
        record_event(
            conn, action="approval.expired", actor_id=requester_id,
            org_id=org_id, target=request_id,
        )
    return [row[0] for row in rows]


def take_if_approved(
    conn: sqlite3.Connection,
    request_id: str,
    *,
    requester_id: str,
    now: datetime | None = None,
) -> dict:
    """Hand the ORIGINAL payload back to the requester's execution context once."""

    request = get_request(conn, request_id)
    if request.requester_id != requester_id:
        raise ApprovalError("only the original requester may execute", status_code=403)
    if request.status != "approved":
        raise ApprovalError(f"request is {request.status}, not approved", status_code=409)
    if _is_expired(request, now or datetime.now(UTC)):
        raise ApprovalError("approved request has expired", status_code=410)
    conn.execute("UPDATE approval_requests SET status = 'completed' WHERE id = ?", (request_id,))
    record_event(
        conn, action="approval.completed", actor_id=requester_id,
        org_id=request.org_id, target=request_id,
    )
    return request.payload


def list_requests(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    requester_id: str | None = None,
    status: str | None = None,
) -> list[ApprovalRequest]:
    filters, params = ["org_id = ?"], [org_id]
    if requester_id is not None:
        filters.append("requester_id = ?")
        params.append(requester_id)
    if status is not None:
        if status not in _STATUS:
            raise ValueError("unknown status")
        filters.append("status = ?")
        params.append(status)
    rows = conn.execute(
        "SELECT id FROM approval_requests WHERE "
        + " AND ".join(filters)
        + " ORDER BY created_at DESC, rowid DESC",
        params,
    ).fetchall()
    return [get_request(conn, row[0]) for row in rows]


__all__ = [
    "ApprovalError",
    "ApprovalRequest",
    "cancel",
    "decide",
    "define_flow",
    "expire_due",
    "flow_for_trigger",
    "get_request",
    "list_requests",
    "request_approval",
    "take_if_approved",
]
