"""First-run bootstrap and EAP_* environment configuration (R9.2)."""

from __future__ import annotations

from pathlib import Path

import pytest

from control_plane.bootstrap import ensure_initial_admin
from control_plane.config import ControlPlaneConfig
from control_plane.database import Database


@pytest.fixture
def database(tmp_path: Path) -> Database:
    store = Database(tmp_path / "cp.db")
    store.initialize()
    return store


def test_bootstrap_creates_platform_admin_once(database: Database, monkeypatch) -> None:
    monkeypatch.setenv("EAP_BOOTSTRAP_ADMIN_PASSWORD", "boot-secret")
    monkeypatch.setenv("EAP_BOOTSTRAP_ORG", "Acme")
    with database.connect() as conn, conn:
        created = ensure_initial_admin(conn)
        assert created == {"org": "Acme", "username": "admin", "user_id": created["user_id"]}
        # The bootstrap credential is flagged for forced rotation on first login.
        assert (
            conn.execute(
                "SELECT must_change_password FROM users WHERE id = ?",
                (created["user_id"],),
            ).fetchone()[0]
            == 1
        )
        # Second run is a no-op even with different settings.
        monkeypatch.setenv("EAP_BOOTSTRAP_ADMIN_PASSWORD", "other")
        assert ensure_initial_admin(conn) is None
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
        roles = conn.execute(
            "SELECT role_id FROM user_roles WHERE user_id = ?", (created["user_id"],)
        ).fetchall()
        assert roles == [("builtin:platform_admin",)]


def test_bootstrap_forced_rotation_can_be_disabled(database: Database, monkeypatch) -> None:
    monkeypatch.setenv("EAP_BOOTSTRAP_ADMIN_PASSWORD", "boot-secret")
    monkeypatch.setenv("EAP_BOOTSTRAP_ADMIN_MUST_CHANGE_PASSWORD", "false")

    with database.connect() as conn, conn:
        created = ensure_initial_admin(conn)

    with database.connect() as conn:
        flag = conn.execute(
            "SELECT must_change_password FROM users WHERE id = ?",
            (created["user_id"],),
        ).fetchone()[0]
    assert flag == 0


def test_from_env_defaults_and_full_override(monkeypatch) -> None:
    for key in list(__import__("os").environ):
        if key.startswith("EAP_"):
            monkeypatch.delenv(key, raising=False)
    defaults = ControlPlaneConfig.from_env()
    assert defaults.port == 8000 and defaults.local_login_enabled is True
    assert defaults.oidc is None

    monkeypatch.setenv("EAP_DATABASE_PATH", "/opt/data/cp.db")
    monkeypatch.setenv("EAP_PORT", "9000")
    monkeypatch.setenv("EAP_LOCAL_LOGIN_ENABLED", "false")
    monkeypatch.setenv("EAP_SESSION_TTL_SECONDS", "600")
    monkeypatch.setenv("EAP_OIDC_ISSUER", "https://idp.example.com")
    monkeypatch.setenv("EAP_OIDC_CLIENT_ID", "cid")
    monkeypatch.setenv("EAP_OIDC_CLIENT_SECRET", "secret")
    monkeypatch.setenv("EAP_OIDC_REDIRECT_URI", "https://eap.example.com/cb")
    monkeypatch.setenv("EAP_OIDC_AUTHORIZATION_ENDPOINT", "https://idp.example.com/auth")
    monkeypatch.setenv("EAP_OIDC_TOKEN_ENDPOINT", "https://idp.example.com/token")
    monkeypatch.setenv("EAP_OIDC_JWKS_URI", "https://idp.example.com/jwks")
    monkeypatch.setenv("EAP_OIDC_ROLE_MAP", '{"eng-admins": "org_admin"}')

    config = ControlPlaneConfig.from_env()
    assert str(config.database_path) == "/opt/data/cp.db"
    assert config.port == 9000 and config.local_login_enabled is False
    assert config.session_ttl_seconds == 600
    assert config.oidc is not None
    assert config.oidc.issuer == "https://idp.example.com"
    assert config.oidc.role_map == {"eng-admins": "org_admin"}
