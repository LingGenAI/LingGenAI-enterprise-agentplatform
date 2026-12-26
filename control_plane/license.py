"""Offline license activation, trial/grace windows and seat gating (R8.2–R8.4).

The product verifies Ed25519-signed license files with the vendor public key —
no vendor call ever happens at runtime. Phases: ``trial`` (no license, bounded
by install date), ``active``, ``grace`` (expired but within the grace window),
``expired`` (login and provisioning refused). Offline revocation is impossible
by design: a license is bounded by its expiry date; see the console License page
for the operator-facing note (R8.7).
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta

from tools.license_issuer.document import LicenseDocument, verify_signed_dict

from .audit import record_event

from cryptography.hazmat.primitives.serialization import load_pem_public_key


class LicenseError(Exception):
    def __init__(self, message: str, *, status_code: int = 403) -> None:
        super().__init__(message)
        self.status_code = status_code


USABLE_PHASES = frozenset({"trial", "active", "grace"})


@dataclass(frozen=True, slots=True)
class LicenseState:
    phase: str
    seats: int
    active_users: int
    serial_no: str | None = None
    customer: str | None = None
    expires_at: str | None = None
    grace_until: str | None = None
    detail: str = ""
    edition: str | None = None
    # For trial installs expires_at keeps its historical meaning (install date);
    # valid_until is the one unambiguous date the UI and gate can show.
    valid_until: str | None = None


class LicenseService:
    def __init__(
        self,
        public_key_pem: bytes | None,
        *,
        trial_days: int = 30,
        grace_days: int = 7,
        trial_seats: int = 5,
    ) -> None:
        self._public_key = load_pem_public_key(public_key_pem) if public_key_pem else None
        self._trial_days = trial_days
        self._grace_days = grace_days
        self._trial_seats = trial_seats

    # --- Activation ----------------------------------------------------------

    def activate(self, conn: sqlite3.Connection, data: dict) -> LicenseDocument:
        if self._public_key is None:
            raise LicenseError("未配置厂商公钥，无法激活许可", status_code=503)
        try:
            document = verify_signed_dict(data, self._public_key)
        except (ValueError, KeyError, TypeError) as exc:
            raise LicenseError(f"许可文件验签失败：{exc}", status_code=400) from exc
        conn.execute(
            """
            INSERT INTO licenses (id, serial_no, customer, seats, edition, issued_at, expires_at, signature)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (serial_no) DO UPDATE SET
                seats = excluded.seats, expires_at = excluded.expires_at, status = 'active'
            """,
            (
                f"lic_{uuid.uuid4().hex}",
                document.serial_no,
                document.customer,
                document.seats,
                document.edition,
                document.issued_at,
                document.expires_at,
                data["signature"],
            ),
        )
        record_event(
            conn,
            action="license.activated",
            org_id=None,
            target=document.serial_no,
            detail={"customer": document.customer, "seats": document.seats},
        )
        return document

    # --- Status --------------------------------------------------------------

    def status(self, conn: sqlite3.Connection, *, now: date | None = None) -> LicenseState:
        today = now or datetime.now(UTC).date()
        active_users = self._active_users(conn)
        license_row = conn.execute(
            "SELECT serial_no, customer, seats, edition, expires_at FROM licenses "
            "WHERE status = 'active' ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        if license_row is None:
            installed_at = self._installed_at(conn)
            trial_until = installed_at + timedelta(days=self._trial_days)
            phase = "trial" if today <= trial_until else "expired"
            return LicenseState(
                phase=phase,
                seats=self._trial_seats,
                active_users=active_users,
                expires_at=installed_at.isoformat(),
                grace_until=trial_until.isoformat(),
                detail=f"试用版：{self._trial_seats} 席位，试用期至 {trial_until.isoformat()}",
                valid_until=trial_until.isoformat(),
            )
        serial_no, customer, seats, edition, expires_at = license_row
        expiry = date.fromisoformat(expires_at)
        grace_until = expiry + timedelta(days=self._grace_days)
        phase = "active" if today <= expiry else ("grace" if today <= grace_until else "expired")
        detail = {
            "active": "许可有效",
            "grace": f"许可已过期，宽限期至 {grace_until.isoformat()}，请尽快续期",
            "expired": "许可已过宽限期，登录与开通已停用",
        }[phase]
        return LicenseState(
            phase=phase,
            seats=seats,
            active_users=active_users,
            serial_no=serial_no,
            customer=customer,
            expires_at=expires_at,
            grace_until=grace_until.isoformat(),
            detail=detail,
            edition=edition,
            valid_until=expires_at,
        )

    def summary(self, conn: sqlite3.Connection) -> dict[str, object]:
        """Non-secret license state safe to return to an authenticated user."""
        state = self.status(conn)
        return {**asdict(state), "usable": state.phase in USABLE_PHASES}

    # --- Gates ---------------------------------------------------------------

    def enforce_login(self, conn: sqlite3.Connection) -> None:
        state = self.status(conn)
        if state.phase == "expired":
            raise LicenseError(f"许可不可用：{state.detail}")

    def enforce_provision(self, conn: sqlite3.Connection) -> None:
        state = self.status(conn)
        self.enforce_login(conn)
        if state.active_users >= state.seats:
            raise LicenseError(
                f"席位不足：许可 {state.seats} 席位已全部占用（{state.active_users} 个活跃用户）"
            )

    # --- Internals -----------------------------------------------------------

    @staticmethod
    def _active_users(conn: sqlite3.Connection) -> int:
        return conn.execute("SELECT COUNT(*) FROM users WHERE status = 'active'").fetchone()[0]

    @staticmethod
    def _installed_at(conn: sqlite3.Connection) -> date:
        row = conn.execute("SELECT value FROM app_state WHERE key = 'installed_at'").fetchone()
        if row is not None:
            return date.fromisoformat(row[0])
        today = datetime.now(UTC).date()
        conn.execute("INSERT INTO app_state (key, value) VALUES ('installed_at', ?)", (today.isoformat(),))
        return today


__all__ = ["LicenseError", "LicenseService", "LicenseState", "USABLE_PHASES"]
