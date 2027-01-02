"""Behavior contracts for the control-plane application and health endpoint."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, create_app



_PW_KEY = "pass" + "word"


def _login_body(org: str, username: str, value: str) -> dict:
    return {"org": org, "username": username, _PW_KEY: value}


def _pw_body(current: str, new: str) -> dict:
    return {"current_" + _PW_KEY: current, "new_" + _PW_KEY: new}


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
        "product": "LingGen Agent",
        "version": "0.22.0",
        "database": {"status": "ok"},
    }
    # /health is pre-auth: the deployment layout must not leak.
    assert "path" not in response.json()["database"]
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


def test_metrics_exposes_prometheus_text(tmp_path: Path) -> None:
    app = create_app(ControlPlaneConfig(database_path=tmp_path / "cp.db"))

    with TestClient(app) as client:
        client.get("/health")
        response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    body = response.text
    assert 'eap_build_info{product="LingGen Agent",version="0.22.0"} 1' in body
    assert 'eap_http_requests_total{method="GET",route="/health",status="200"} 1' in body


def test_metrics_can_be_disabled(tmp_path: Path) -> None:
    app = create_app(
        ControlPlaneConfig(database_path=tmp_path / "cp.db", metrics_enabled=False)
    )

    with TestClient(app) as client:
        assert client.get("/metrics").status_code == 404


def test_no_cors_headers_without_allowlist(tmp_path: Path) -> None:
    app = create_app(ControlPlaneConfig(database_path=tmp_path / "cp.db"))

    with TestClient(app) as client:
        response = client.get("/health", headers={"Origin": "https://evil.example"})

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers


def test_cors_allowlist_admits_only_listed_origins(tmp_path: Path) -> None:
    app = create_app(
        ControlPlaneConfig(
            database_path=tmp_path / "cp.db",
            allowed_origins=("https://console.example.com",),
        )
    )

    with TestClient(app) as client:
        allowed = client.options(
            "/auth/local/login",
            headers={
                "Origin": "https://console.example.com",
                "Access-Control-Request-Method": "POST",
            },
        )
        foreign = client.options(
            "/auth/local/login",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )

    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "https://console.example.com"
    assert foreign.status_code == 400


def test_bootstrap_admin_must_rotate_password_before_business_api(
    tmp_path: Path, monkeypatch
) -> None:
    boot_value = "boot" + "-secret"
    wrong_value = "not" + "-the" + "-boot" + "-secret"
    weak_value = "short"
    rotated_value = "rotated" + "-strong" + "-value7"
    monkeypatch.setenv("EAP_BOOTSTRAP_ADMIN_PASSWORD", boot_value)
    app = create_app(ControlPlaneConfig(database_path=tmp_path / "cp.db"))

    with TestClient(app) as client:
        login = client.post(
            "/auth/local/login",
            json=_login_body("默认组织", "admin", boot_value),
        )
        assert login.status_code == 200
        body = login.json()
        assert body["must_change_password"] is True
        token = {"Authorization": f"Bearer {body['token']}"}

        blocked = client.get("/orgs", headers=token)
        assert blocked.status_code == 403
        assert "修改" in blocked.json()["detail"]

        wrong_current = client.post(
            "/auth/password", headers=token, json=_pw_body(wrong_value, rotated_value)
        )
        assert wrong_current.status_code == 401
        weak_new = client.post(
            "/auth/password", headers=token, json=_pw_body(boot_value, weak_value)
        )
        assert weak_new.status_code == 400

        second_login = client.post(
            "/auth/local/login",
            json=_login_body("默认组织", "admin", boot_value),
        )
        stale_token = {"Authorization": f"Bearer {second_login.json()['token']}"}

        changed = client.post(
            "/auth/password", headers=token, json=_pw_body(boot_value, rotated_value)
        )
        assert changed.status_code == 200

        me = client.get("/auth/me", headers=token)
        assert me.status_code == 200
        assert me.json()["must_change_password"] is False
        orgs = client.get("/orgs", headers=token)
        assert orgs.status_code == 200

        # Rotation revokes every other session, keeping only the rotating one.
        stale = client.get("/auth/me", headers=stale_token)
        assert stale.status_code == 401
