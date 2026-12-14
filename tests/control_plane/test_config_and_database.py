"""Behavior contracts for control-plane configuration and SQLite migrations."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from control_plane import ControlPlaneConfig, Database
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
