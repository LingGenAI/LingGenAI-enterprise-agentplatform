"""Context candidate review queue (W2 / ECL contract slice).

The full Enterprise Context Layer lives in its own PostgreSQL store; this
SQLite table is the control plane's lightweight review queue behind
``/context/candidates``: submissions land as ``pending`` and need a reviewer
holding ``context.review`` who is not the author (separation of duties).
Every read/write is scoped to the caller's organization.
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass

from .notifications import notify

STATUSES: tuple[str, ...] = ("pending", "approved", "rejected")
SCOPES: tuple[str, ...] = ("personal", "team", "org")
KINDS: tuple[str, ...] = ("fact", "decision", "skill", "episode")

_COLUMNS = (
    "id, org_id, author_id, title, content, kind, scope, status, "
    "reviewer_id, created_at, decided_at"
)


class CandidateError(Exception):
    """A review-queue refusal safe to surface to the client."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class Candidate:
    id: str
    org_id: str
    author_id: str
    title: str
    content: str
    kind: str
    scope: str
    status: str
    reviewer_id: str | None
    created_at: str
    decided_at: str | None


def _row_to_candidate(row: tuple) -> Candidate:
    return Candidate(*row)


def get_candidate(
    conn: sqlite3.Connection, candidate_id: str, *, org_id: str
) -> Candidate:
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM context_candidates WHERE id = ? AND org_id = ?",
        (candidate_id, org_id),
    ).fetchone()
    if row is None:
        raise CandidateError("candidate not found", status_code=404)
    return _row_to_candidate(row)


def submit_candidate(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    author_id: str,
    title: str,
    content: str,
    kind: str = "fact",
    scope: str = "team",
) -> Candidate:
    clean_title = title.strip()
    if not clean_title:
        raise CandidateError("title must not be empty")
    if not content.strip():
        raise CandidateError("content must not be empty")
    if kind not in KINDS:
        raise CandidateError(f"kind must be one of {', '.join(KINDS)}")
    if scope not in SCOPES:
        raise CandidateError(f"scope must be one of {', '.join(SCOPES)}")
    candidate_id = f"cand_{uuid.uuid4().hex}"
    conn.execute(
        """
        INSERT INTO context_candidates
            (id, org_id, author_id, title, content, kind, scope, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')
        """,
        (candidate_id, org_id, author_id, clean_title, content, kind, scope),
    )
    # W35: the reviewers learn a candidate is waiting — from their inbox,
    # not by polling the review queue (same shape as W27's approver notice).
    # Unlike approvals (a named approver ROLE), candidacy is governed by a
    # PERMISSION code — holders come from builtin or custom roles alike.
    for (reviewer_id,) in conn.execute(
        """
        SELECT DISTINCT ur.user_id
        FROM user_roles ur
        JOIN roles r ON r.id = ur.role_id
        JOIN role_permissions rp ON rp.role_id = r.id
        WHERE rp.permission_code = 'context.review'
          AND (r.org_id = ? OR (r.org_id IS NULL AND r.builtin = 1))
        """,
        (org_id,),
    ).fetchall():
        notify(
            conn,
            org_id=org_id,
            recipient_id=reviewer_id,
            kind="candidate.pending",
            title=f"待评审：{clean_title}",
            detail={"candidate_id": candidate_id, "kind": kind, "scope": scope},
        )
    return get_candidate(conn, candidate_id, org_id=org_id)


def list_candidates(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    author_id: str | None = None,
    status: str | None = None,
) -> list[Candidate]:
    filters, params = ["org_id = ?"], [org_id]
    if author_id is not None:
        filters.append("author_id = ?")
        params.append(author_id)
    if status is not None:
        if status not in STATUSES:
            raise CandidateError("unknown status")
        filters.append("status = ?")
        params.append(status)
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM context_candidates WHERE "
        + " AND ".join(filters)
        + " ORDER BY created_at DESC, rowid DESC",
        params,
    ).fetchall()
    return [_row_to_candidate(row) for row in rows]


def decide_candidate(
    conn: sqlite3.Connection,
    candidate_id: str,
    *,
    org_id: str,
    reviewer_id: str,
    approved: bool,
) -> Candidate:
    candidate = get_candidate(conn, candidate_id, org_id=org_id)
    if candidate.status != "pending":
        raise CandidateError(
            f"candidate is {candidate.status}, not pending", status_code=409
        )
    if reviewer_id == candidate.author_id:
        raise CandidateError(
            "self-review is not allowed: reviewer must differ from the author",
            status_code=403,
        )
    status = "approved" if approved else "rejected"
    conn.execute(
        """
        UPDATE context_candidates
        SET status = ?, reviewer_id = ?, decided_at = CURRENT_TIMESTAMP
        WHERE id = ? AND org_id = ?
        """,
        (status, reviewer_id, candidate_id, org_id),
    )
    return get_candidate(conn, candidate_id, org_id=org_id)


__all__ = [
    "KINDS",
    "SCOPES",
    "STATUSES",
    "Candidate",
    "CandidateError",
    "decide_candidate",
    "get_candidate",
    "list_candidates",
    "submit_candidate",
]
