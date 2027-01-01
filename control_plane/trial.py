"""Trial account lifecycle: invite-only registration, expiry, conversion (R-T2).

A trial user is a normal directory user plus ``trial_status``/``trial_expires_at``.
Expiry closes the account through the existing ``ProfileLifecycle.freeze_user``
(park the Hermes Profile, delete sessions, mark the user disabled), so a trial
can never keep running after its deadline. The deadline is enforced in three
places that cannot disagree: the periodic sweep, the login path (lazy sweep, so
an expired trial is refused even before the sweeper runs), and conversion.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

from .audit import record_event
from .invites import InviteError, consume_invite
from .profiles import ProfileLifecycle
from .rbac import assign_role
from .security import hash_password

TRIAL_ACTIVE = "active"
TRIAL_EXPIRED = "expired"
TRIAL_CONVERTED = "converted"


class TrialError(Exception):
    """A trial lifecycle refusal safe to surface to the caller."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _format(moment: datetime) -> str:
    return moment.isoformat()


def _parse(raw: str) -> datetime:
    moment = datetime.fromisoformat(raw)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _validate_credentials(username: str, password: str) -> None:
    if not username or not username.strip():
        raise TrialError("username must not be empty")
    if len(username) > 128:
        raise TrialError("username is too long")
    if not password or len(password) < 8:
        raise TrialError("password must be at least 8 characters")


def register_trial(
    conn: sqlite3.Connection,
    *,
    code: str,
    username: str,
    password: str,
    lifecycle: ProfileLifecycle,
    license_service,
    now: datetime | None = None,
) -> str:
    """Create a trial user from an invite code in the caller's transaction.

    Invite consumption, provisioning, role assignment and the audit event are
    one transaction: a refused invite or an exhausted license leaves no account
    behind. Provisioning the Hermes Profile is the same filesystem side effect
    the console provisioning path already accepts.
    """

    _validate_credentials(username, password)
    moment = now or _utcnow()
    license_service.enforce_provision(conn)
    _invite_id, org_id, role, trial_days = consume_invite(conn, code, now=moment)
    user_id = lifecycle.provision_user(
        conn,
        org_id,
        username.strip(),
        password_hash=hash_password(password),
    )
    expires_at = moment + timedelta(days=trial_days)
    conn.execute(
        """
        UPDATE users SET trial_status = ?, trial_expires_at = ? WHERE id = ?
        """,
        (TRIAL_ACTIVE, _format(expires_at), user_id),
    )
    _assign_trial_role(conn, user_id, org_id, role)
    record_event(
        conn,
        action="trial.register",
        actor_id=user_id,
        org_id=org_id,
        target=user_id,
        detail={"role": role, "trial_days": trial_days},
    )
    return user_id


def _assign_trial_role(
    conn: sqlite3.Connection, user_id: str, org_id: str, role: str
) -> None:
    row = conn.execute(
        """
        SELECT id FROM roles
        WHERE name = ? AND (org_id = ? OR (org_id IS NULL AND builtin = 1))
        """,
        (role, org_id),
    ).fetchone()
    if row is None:
        raise TrialError(f"invite role no longer exists: {role}")
    assign_role(conn, user_id, row[0])


def _close_account(conn: sqlite3.Connection, user_id: str, lifecycle: ProfileLifecycle) -> None:
    """Freeze the Profile and disable the user, tolerating a missing Profile dir.

    A missing profile directory must not leave the account active: the status
    and session cleanup still run so the account is closed either way.
    """

    try:
        lifecycle.freeze_user(conn, user_id)
    except FileNotFoundError:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.execute(
            "UPDATE users SET status = 'disabled', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (user_id,),
        )


def _expire_user(
    conn: sqlite3.Connection,
    user_id: str,
    org_id: str,
    lifecycle: ProfileLifecycle,
) -> bool:
    """Close one overdue trial exactly once, even under a concurrent sweep.

    The conditional UPDATE claims the expiry: when a login-time sweep and the
    background sweeper race the same account, only one of them freezes it and
    writes the audit event.
    """

    claimed = conn.execute(
        """
        UPDATE users SET trial_status = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND trial_status = ?
        """,
        (TRIAL_EXPIRED, user_id, TRIAL_ACTIVE),
    )
    if claimed.rowcount != 1:
        return False
    _close_account(conn, user_id, lifecycle)
    record_event(
        conn,
        action="trial.expired",
        actor_id=user_id,
        org_id=org_id,
        target=user_id,
    )
    return True


def sweep_expired_trials(
    conn: sqlite3.Connection,
    lifecycle: ProfileLifecycle,
    *,
    now: datetime | None = None,
) -> list[str]:
    """Close every trial whose deadline has passed; returns the expired user ids."""

    moment = _format(now or _utcnow())
    rows = conn.execute(
        """
        SELECT id, org_id FROM users
        WHERE trial_status = ? AND trial_expires_at IS NOT NULL AND trial_expires_at <= ?
        """,
        (TRIAL_ACTIVE, moment),
    ).fetchall()
    expired = []
    for user_id, org_id in rows:
        if _expire_user(conn, user_id, org_id, lifecycle):
            expired.append(user_id)
    return expired


def enforce_trial_on_login(
    conn: sqlite3.Connection,
    user_id: str,
    lifecycle: ProfileLifecycle,
    *,
    now: datetime | None = None,
) -> None:
    """Refuse a login whose trial has ended, closing an overdue one on the spot.

    Runs BEFORE the generic "user is not active" check so an expired trial
    always gets the same answer: whether the background sweeper already closed
    the account or this login is the first to notice, the caller is told the
    trial ended rather than getting an opaque disabled-account message.
    """

    row = conn.execute(
        "SELECT org_id, trial_status, trial_expires_at FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    if row is None or row[1] not in (TRIAL_ACTIVE, TRIAL_EXPIRED):
        return
    if row[1] == TRIAL_ACTIVE and row[2] is not None and _parse(row[2]) > (now or _utcnow()):
        return
    if row[1] == TRIAL_ACTIVE:
        _expire_user(conn, user_id, row[0], lifecycle)
        # The refusal is raised as an exception, which rolls the login
        # transaction back; commit the closure first so the account stays
        # expired/disabled instead of reverting to active.
        conn.commit()
    raise TrialError("trial has expired; contact your administrator to convert the account",
                     status_code=403)


def convert_trial(
    conn: sqlite3.Connection,
    user_id: str,
    *,
    actor_id: str,
    lifecycle: ProfileLifecycle,
) -> None:
    """Turn a trial (active or already expired) into a full account.

    An expired trial is re-enabled through the same resume path an admin uses,
    so its Profile starts serving again; the trial markers are cleared.
    """

    row = conn.execute(
        "SELECT org_id, status, trial_status FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    if row is None:
        raise TrialError("user not found", status_code=404)
    if row[2] is None:
        raise TrialError("user is not a trial account")
    if row[2] == TRIAL_CONVERTED:
        return
    if row[1] == "removed":
        raise TrialError("removed users cannot be converted", status_code=403)
    if row[1] != "active":
        _reopen_expired(conn, user_id, lifecycle)
    conn.execute(
        """
        UPDATE users
        SET trial_status = ?, trial_expires_at = NULL, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (TRIAL_CONVERTED, user_id),
    )
    record_event(
        conn,
        action="trial.converted",
        actor_id=actor_id,
        org_id=row[0],
        target=user_id,
    )


def extend_trial(
    conn: sqlite3.Connection,
    user_id: str,
    *,
    days: int,
    actor_id: str,
    lifecycle: ProfileLifecycle,
    now: datetime | None = None,
) -> str:
    """Push a trial's deadline forward by ``days`` and re-open an expired one."""

    if days <= 0:
        raise TrialError("days must be positive")
    row = conn.execute(
        "SELECT org_id, status, trial_status, trial_expires_at FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    if row is None:
        raise TrialError("user not found", status_code=404)
    if row[2] not in (TRIAL_ACTIVE, TRIAL_EXPIRED):
        raise TrialError("user has no extendable trial")
    moment = now or _utcnow()
    base = _parse(row[3]) if row[3] else moment
    expires_at = max(base, moment) + timedelta(days=days)
    if row[2] == TRIAL_EXPIRED and row[1] != "active":
        _reopen_expired(conn, user_id, lifecycle)
    conn.execute(
        """
        UPDATE users
        SET trial_status = ?, trial_expires_at = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (TRIAL_ACTIVE, _format(expires_at), user_id),
    )
    record_event(
        conn,
        action="trial.extended",
        actor_id=actor_id,
        org_id=row[0],
        target=user_id,
        detail={"days": days, "trial_expires_at": _format(expires_at)},
    )
    return _format(expires_at)


def _reopen_expired(
    conn: sqlite3.Connection, user_id: str, lifecycle: ProfileLifecycle
) -> None:
    try:
        lifecycle.resume_user(conn, user_id)
    except FileNotFoundError:
        conn.execute(
            "UPDATE users SET status = 'active', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (user_id,),
        )


def trial_info(conn: sqlite3.Connection, user_id: str) -> dict | None:
    """The ``/auth/me`` trial block: status, deadline, and remaining seconds."""

    row = conn.execute(
        "SELECT trial_status, trial_expires_at FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    if row is None or row[0] is None:
        return None
    remaining = None
    if row[1] is not None and row[0] == TRIAL_ACTIVE:
        remaining = max(0, int((_parse(row[1]) - _utcnow()).total_seconds()))
    return {"status": row[0], "expires_at": row[1], "remaining_seconds": remaining}


__all__ = [
    "TRIAL_ACTIVE",
    "TRIAL_CONVERTED",
    "TRIAL_EXPIRED",
    "InviteError",
    "TrialError",
    "convert_trial",
    "enforce_trial_on_login",
    "extend_trial",
    "register_trial",
    "sweep_expired_trials",
    "trial_info",
]
