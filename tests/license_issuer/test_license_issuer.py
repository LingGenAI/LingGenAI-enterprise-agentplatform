"""License issuer: signing roundtrip, tamper detection, ledger stats, CSV."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from tools.license_issuer.cli import main
from tools.license_issuer.document import build_document, new_serial_no, verify_signed_dict
from tools.license_issuer.ledger import LicenseLedger


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    assert main(["init", "--out-dir", str(tmp_path / "keys")]) == 0
    return tmp_path


def _issue(workspace: Path, customer: str, seats: int, name: str, days: int = 365) -> Path:
    out = workspace / f"{name}.json"
    assert main(
        [
            "issue",
            "--key", str(workspace / "keys/issuer-private.pem"),
            "--ledger", str(workspace / "ledger.db"),
            "--customer", customer,
            "--seats", str(seats),
            "--days", str(days),
            "--out", str(out),
        ]
    ) == 0
    return out


def test_issue_and_offline_verify_roundtrip(workspace: Path, capsys) -> None:
    license_file = _issue(workspace, "Acme Corp", 50, "acme")
    data = json.loads(license_file.read_text())
    assert data["customer"] == "Acme Corp" and data["seats"] == 50
    assert data["serial_no"].startswith("LG-")

    assert main([
        "verify", "--public-key", str(workspace / "keys/issuer-public.pem"),
        "--file", str(license_file),
    ]) == 0
    assert "验签通过" in capsys.readouterr().out


def test_tampered_license_fails_verification(workspace: Path) -> None:
    license_file = _issue(workspace, "Acme Corp", 50, "tampered")
    data = json.loads(license_file.read_text())
    data["seats"] = 50000  # attacker inflates seats
    license_file.write_text(json.dumps(data))

    from cryptography.hazmat.primitives.serialization import load_pem_public_key

    public_key = load_pem_public_key((workspace / "keys/issuer-public.pem").read_bytes())
    with pytest.raises(ValueError, match="signature is invalid"):
        verify_signed_dict(data, public_key)


def test_serial_numbers_are_unique_and_ledger_stats_aggregate(workspace: Path) -> None:
    _issue(workspace, "Acme Corp", 50, "a1")
    _issue(workspace, "Acme Corp", 30, "a2")
    _issue(workspace, "Beta Ltd", 10, "b1")

    ledger = LicenseLedger(workspace / "ledger.db")
    rows = ledger.list()
    assert len(rows) == 3
    assert len({row[0] for row in rows}) == 3
    stats = ledger.stats_by_customer()
    assert stats == [("Acme Corp", 2, 80), ("Beta Ltd", 1, 10)]

    csv_text = ledger.export_csv()
    assert csv_text.splitlines()[0].startswith("serial_no,customer,seats")
    assert len(csv_text.strip().splitlines()) == 4

    # 台账主键约束：同一序列号不可重复登记。
    with pytest.raises(Exception):
        with ledger._connect() as conn, conn:
            conn.execute(
                "INSERT INTO issued_licenses (serial_no, customer, seats, edition, issued_at, expires_at, signature) "
                "VALUES (?, 'X', 1, 'standard', '2026-01-01', '2027-01-01', 'sig')",
                (rows[0][0],),
            )


def test_document_validation_and_expiry_window() -> None:
    today = date(2026, 12, 15)
    document = build_document(customer="Acme", seats=5, validity_days=30, today=today)
    assert document.issued_at == "2026-12-15"
    assert document.expires_at == "2027-01-14"
    assert new_serial_no(today).startswith("LG-20261215-")

    with pytest.raises(ValueError, match="seats"):
        build_document(customer="Acme", seats=0)
    with pytest.raises(ValueError, match="customer"):
        build_document(customer="  ", seats=5)
    with pytest.raises(ValueError, match="validity_days"):
        build_document(customer="Acme", seats=5, validity_days=0)
