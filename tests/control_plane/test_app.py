"""Behavior contracts for the control-plane application and health endpoint."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, create_app


def test_create_app_defers_database_io_until_startup(tmp_path: Path) -> None:
    database_path = tmp_path / "control-plane.db"

    app = create_app(ControlPlaneConfig(database_path=database_path))

    assert not database_path.exists()
    assert app.state.control_plane_config.database_path == database_path


def test_health_reports_product_database_and_migrated_schema(tmp_path: Path) -> None:
    database_path = tmp_path / "control-plane.db"
    app = create_app(ControlPlaneConfig(database_path=database_path))

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "product": "LingGenAI-enterprise-agent-platform",
        "version": "0.1.0",
        "database": {"status": "ok", "path": str(database_path)},
    }
    with sqlite3.connect(database_path) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert {
        "organizations",
        "teams",
        "users",
        "roles",
        "permissions",
        "role_permissions",
        "user_roles",
        "schema_migrations",
    } <= tables


def test_health_returns_503_when_database_check_fails(
    tmp_path: Path, monkeypatch
) -> None:
    app = create_app(
        ControlPlaneConfig(database_path=tmp_path / "control-plane.db")
    )

    def fail_check() -> None:
        raise sqlite3.OperationalError("database unavailable")

    with TestClient(app) as client:
        monkeypatch.setattr(app.state.database, "check", fail_check)
        response = client.get("/health")

    assert response.status_code == 503
    assert response.json()["status"] == "unavailable"
    assert response.json()["database"]["status"] == "unavailable"
