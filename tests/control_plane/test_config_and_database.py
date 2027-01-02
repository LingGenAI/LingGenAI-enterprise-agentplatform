"""Behavior contracts for control-plane configuration and SQLite migrations."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from control_plane import ControlPlaneConfig, Database
from control_plane.config import _parse_origins
from control_plane.database import MIGRATIONS


def test_config_normalizes_path_and_host(tmp_path: Path) -> None:
    config = ControlPlaneConfig(
        database_path=str(tmp_path / "metadata.db"),
        host="  127.0.0.1  ",
        port=8100,
    )

    assert config.database_path == tmp_path / "metadata.db"
    assert config.host == "127.0.0.1"
    assert config.port == 8100


@pytest.mark.parametrize(
    "factory",
    [
        lambda: ControlPlaneConfig(database_path="   "),
        lambda: ControlPlaneConfig(host=""),
        lambda: ControlPlaneConfig(port=True),
        lambda: ControlPlaneConfig(port=0),
        lambda: ControlPlaneConfig(port=65536),
    ],
)
def test_config_rejects_invalid_runtime_values(
    factory: Callable[[], ControlPlaneConfig],
) -> None:
    with pytest.raises(ValueError):
        factory()


def test_migrations_are_idempotent_and_preserve_data(tmp_path: Path) -> None:
    database = Database(tmp_path / "metadata.db")
    database.initialize()
    with database.connect() as connection, connection:
        connection.execute("INSERT INTO organizations (id, name) VALUES (?, ?)", ("org-1", "Acme"))

    database.initialize()

    with database.connect() as connection:
        organizations = connection.execute(
            "SELECT id, name FROM organizations"
        ).fetchall()
        migrations = connection.execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        ).fetchall()
        builtin_roles = connection.execute(
            "SELECT name FROM roles WHERE org_id IS NULL AND builtin = 1"
        ).fetchall()
    assert organizations == [("org-1", "Acme")]
    assert migrations == [(migration.version,) for migration in MIGRATIONS]
    assert {row[0] for row in builtin_roles} == {
        "platform_admin",
        "org_admin",
        "auditor",
        "user",
    }


def test_initialize_enables_wal_and_busy_timeout(tmp_path: Path) -> None:
    database = Database(tmp_path / "metadata.db")
    database.initialize()

    with database.connect() as connection:
        journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
        busy_timeout = connection.execute("PRAGMA busy_timeout").fetchone()[0]
        foreign_keys = connection.execute("PRAGMA foreign_keys").fetchone()[0]

    assert str(journal_mode).lower() == "wal"
    # The bridge line kept the EAP line's hardening: a 30 s wait so short
    # writer/writer overlaps (HTTP request vs. background sweeper) queue
    # instead of surfacing a spurious "database is locked".
    assert busy_timeout == 30000
    assert foreign_keys == 1


def test_origin_allowlist_parses_validates_and_deduplicates() -> None:
    assert _parse_origins("https://console.example.com, http://localhost:5173 ") == (
        "https://console.example.com",
        "http://localhost:5173",
    )
    assert _parse_origins("https://a.example, https://a.example") == ("https://a.example",)
    assert _parse_origins("") == ()

    for raw in ("console.example.com", "ftp://x.example", "https://a.example/app"):
        with pytest.raises(ValueError):
            _parse_origins(raw)


def test_lockout_and_password_policy_validation() -> None:
    with pytest.raises(ValueError):
        ControlPlaneConfig(login_lockout_threshold=-1)
    with pytest.raises(ValueError):
        ControlPlaneConfig(login_lockout_threshold=1, login_lockout_window_seconds=0)
    with pytest.raises(ValueError):
        ControlPlaneConfig(password_min_length=7)


def test_from_env_reads_hardening_settings(monkeypatch) -> None:
    import os

    for key in list(os.environ):
        if key.startswith("EAP_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("EAP_LOGIN_LOCKOUT_THRESHOLD", "7")
    monkeypatch.setenv("EAP_LOGIN_LOCKOUT_WINDOW_SECONDS", "1200")
    monkeypatch.setenv("EAP_PASSWORD_MIN_LENGTH", "16")
    monkeypatch.setenv("EAP_ALLOWED_ORIGINS", "https://console.example.com,https://web.example.com")
    monkeypatch.setenv("EAP_METRICS_ENABLED", "false")

    config = ControlPlaneConfig.from_env()
    assert config.login_lockout_threshold == 7
    assert config.login_lockout_window_seconds == 1200
    assert config.password_min_length == 16
    assert config.allowed_origins == (
        "https://console.example.com",
        "https://web.example.com",
    )
    assert config.metrics_enabled is False
