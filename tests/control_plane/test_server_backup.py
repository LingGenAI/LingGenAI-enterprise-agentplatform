"""Behaviour contracts for the enterprise-server SQLite backup script."""

from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

import pytest

from control_plane import Database

_SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "server" / "backup.py"
_spec = importlib.util.spec_from_file_location("enterprise_server_backup", _SCRIPT)
assert _spec is not None and _spec.loader is not None
backup_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(backup_module)


def _seeded_database(tmp_path: Path) -> Path:
    database = Database(tmp_path / "control_plane.db")
    database.initialize()
    with database.connect() as conn, conn:
        conn.execute(
            "INSERT INTO organizations (id, name) VALUES (?, ?)", ("org-1", "Acme")
        )
    return database.path


def test_backup_snapshots_a_live_wal_database(tmp_path: Path) -> None:
    source = _seeded_database(tmp_path)
    out_dir = tmp_path / "backups"

    result = backup_module.backup(source, out_dir, stamp="t1")

    target = Path(result["path"])
    assert target.is_file()
    assert result["integrity"] == "ok"
    with sqlite3.connect(f"file:{target}?mode=ro", uri=True) as check:
        rows = check.execute("SELECT id, name FROM organizations").fetchall()
    assert rows == [("org-1", "Acme")]


def test_backup_prunes_old_copies(tmp_path: Path) -> None:
    source = _seeded_database(tmp_path)
    out_dir = tmp_path / "backups"

    for stamp in ("t1", "t2", "t3"):
        backup_module.backup(source, out_dir, keep=2, stamp=stamp)

    remaining = sorted(path.name for path in out_dir.glob("control-plane-*.db"))
    assert remaining == ["control-plane-t2.db", "control-plane-t3.db"]


def test_backup_rejects_a_missing_database(tmp_path: Path) -> None:
    with pytest.raises(sqlite3.OperationalError):
        backup_module.backup(tmp_path / "missing.db", tmp_path / "backups", stamp="t1")
