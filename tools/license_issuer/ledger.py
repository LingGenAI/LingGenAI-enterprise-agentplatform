"""Vendor-side issuance ledger (D9): SQLite, per-customer stats, CSV export.

The ledger lives only on the vendor's machine — it is never part of the
customer deliverable. Serial numbers are unique primary keys.
"""

from __future__ import annotations

import csv
import io
import sqlite3
from pathlib import Path

from .document import LicenseDocument

_SCHEMA = """
CREATE TABLE IF NOT EXISTS issued_licenses (
    serial_no TEXT PRIMARY KEY,
    customer TEXT NOT NULL,
    seats INTEGER NOT NULL,
    edition TEXT NOT NULL,
    issued_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    signature TEXT NOT NULL,
    file_path TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""


class LicenseLedger:
    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def record(
        self,
        document: LicenseDocument,
        *,
        signature: str,
        file_path: str | None = None,
    ) -> None:
        with self._connect() as conn, conn:
            conn.execute(
                """
                INSERT INTO issued_licenses (
                    serial_no, customer, seats, edition, issued_at, expires_at, signature, file_path
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    document.serial_no,
                    document.customer,
                    document.seats,
                    document.edition,
                    document.issued_at,
                    document.expires_at,
                    signature,
                    file_path,
                ),
            )

    def list(self, *, customer: str | None = None) -> list[tuple]:
        query = (
            "SELECT serial_no, customer, seats, edition, issued_at, expires_at, status "
            "FROM issued_licenses"
        )
        params: tuple[str, ...] = ()
        if customer is not None:
            query += " WHERE customer = ?"
            params = (customer,)
        with self._connect() as conn:
            return conn.execute(query + " ORDER BY created_at DESC", params).fetchall()

    def stats_by_customer(self) -> list[tuple]:
        """(customer, license_count, total_seats) per customer (R8.5)."""

        with self._connect() as conn:
            return conn.execute(
                """
                SELECT customer, COUNT(*), SUM(seats)
                FROM issued_licenses GROUP BY customer ORDER BY customer
                """
            ).fetchall()

    def export_csv(self) -> str:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["serial_no", "customer", "seats", "edition", "issued_at", "expires_at", "status"])
        writer.writerows(self.list())
        return buffer.getvalue()


__all__ = ["LicenseLedger"]
