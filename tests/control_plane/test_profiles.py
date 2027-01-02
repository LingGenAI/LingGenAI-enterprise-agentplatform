"""Integration contracts for user/Profile lifecycle and tenant data isolation."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from control_plane import Database
from control_plane.profiles import (
    HermesProfileAdapter,
    ProfileLifecycle,
    RegistryProfileAdapter,
    default_profile_adapter,
)
from control_plane.rbac import create_organization, create_team, create_user
from hermes_cli.profiles import profiles_to_serve


@pytest.fixture
def hermes_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / ".hermes"
    root.mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(root))
    return root


@pytest.fixture
def database(tmp_path: Path) -> Database:
    store = Database(tmp_path / "control-plane.db")
    store.initialize()
    return store


def _write_private_stores(profile_home: Path, owner: str) -> None:
    files = {
        "memories/MEMORY.md": f"{owner} memory",
        f"skills/{owner}/SKILL.md": f"{owner} skill",
        ".env": f"{owner.upper()}_CREDENTIAL=test-only\n",
        f"sessions/{owner}.json": f'{{"owner": "{owner}"}}',
    }
    for relative, content in files.items():
        path = profile_home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def test_provisioned_users_have_independent_hermes_profile_stores(
    hermes_root: Path,
    database: Database,
) -> None:
    adapter = HermesProfileAdapter()
    lifecycle = ProfileLifecycle(adapter)
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        alice = lifecycle.provision_user(conn, org_id, "alice")
        bob = lifecycle.provision_user(conn, org_id, "bob")
        bindings = dict(
            conn.execute(
                "SELECT username, profile_id FROM users ORDER BY username"
            ).fetchall()
        )

    assert bindings == {"alice": alice, "bob": bob}
    alice_home = adapter.path(alice)
    bob_home = adapter.path(bob)
    assert alice_home != bob_home
    assert alice_home.parent == bob_home.parent == hermes_root / "profiles"

    _write_private_stores(alice_home, "alice")
    _write_private_stores(bob_home, "bob")

    assert (alice_home / "memories/MEMORY.md").read_text() == "alice memory"
    assert (bob_home / "memories/MEMORY.md").read_text() == "bob memory"
    assert (alice_home / ".env").read_text() == "ALICE_CREDENTIAL=test-only\n"
    assert (bob_home / ".env").read_text() == "BOB_CREDENTIAL=test-only\n"
    assert not (alice_home / "skills/bob").exists()
    assert not (bob_home / "skills/alice").exists()
    assert not (alice_home / "sessions/bob.json").exists()
    assert not (bob_home / "sessions/alice.json").exists()


def test_binding_rejects_shared_profiles_and_keeps_disabled_users_frozen(
    hermes_root: Path,
    database: Database,
) -> None:
    adapter = HermesProfileAdapter()
    lifecycle = ProfileLifecycle(adapter)
    adapter.create("imported-profile")
    adapter.create("disabled-profile")
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        alice = create_user(conn, org_id, "alice")
        bob = create_user(conn, org_id, "bob")
        disabled = create_user(conn, org_id, "disabled", status="disabled")

        lifecycle.bind_profile(conn, alice, "imported-profile")
        lifecycle.bind_profile(conn, disabled, "disabled-profile")

        with pytest.raises(ValueError, match="already bound"):
            lifecycle.bind_profile(conn, bob, "imported-profile")
        with pytest.raises(ValueError, match="shared default"):
            lifecycle.bind_profile(conn, bob, "default")
        with pytest.raises(ValueError, match="must exist"):
            lifecycle.bind_profile(conn, bob, "missing-profile")

    assert adapter.is_frozen("disabled-profile")
    assert not adapter.is_frozen("imported-profile")


def test_freeze_revokes_only_target_sessions_and_resume_restores_routes(
    hermes_root: Path,
    database: Database,
) -> None:
    adapter = HermesProfileAdapter()
    lifecycle = ProfileLifecycle(adapter)
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        team_id = create_team(conn, org_id, "Engineering")
        alice = lifecycle.provision_user(conn, org_id, "alice", team_id=team_id)
        bob = lifecycle.provision_user(conn, org_id, "bob")
        conn.executemany(
            """
            INSERT INTO sessions (id, user_id, token_hash, expires_at, idp)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                ("session-a1", alice, "hash-a1", "2099-01-01T00:00:00Z", "local"),
                ("session-a2", alice, "hash-a2", "2099-01-01T00:00:00Z", "oidc"),
                ("session-b1", bob, "hash-b1", "2099-01-01T00:00:00Z", "local"),
            ],
        )
        retained = adapter.path(alice) / "memories/MEMORY.md"
        retained.write_text("retained after disable", encoding="utf-8")

        lifecycle.freeze_user(conn, alice)

        assert adapter.is_frozen(alice)
        assert not adapter.is_frozen(bob)
        assert conn.execute(
            "SELECT status FROM users WHERE id = ?", (alice,)
        ).fetchone()[0] == "disabled"
        assert conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE user_id = ?", (alice,)
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE user_id = ?", (bob,)
        ).fetchone()[0] == 1
        served = dict(profiles_to_serve(multiplex=True))
        assert alice not in served and bob in served
        assert retained.read_text(encoding="utf-8") == "retained after disable"

        lifecycle.resume_user(conn, alice)

        assert not adapter.is_frozen(alice)
        assert conn.execute(
            "SELECT status FROM users WHERE id = ?", (alice,)
        ).fetchone()[0] == "active"
        assert alice in dict(profiles_to_serve(multiplex=True))

        lifecycle.freeze_user(conn, alice, removed=True)
        assert conn.execute(
            "SELECT status, team_id FROM users WHERE id = ?", (alice,)
        ).fetchone() == ("removed", None)
        with pytest.raises(ValueError, match="cannot be resumed"):
            lifecycle.resume_user(conn, alice)


def test_registry_adapter_keeps_user_management_working_without_hermes_runtime(
    database: Database,
) -> None:
    """Slim-server contract: no Hermes runtime on disk, registry still works."""

    lifecycle = ProfileLifecycle(RegistryProfileAdapter())
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        alice = lifecycle.provision_user(conn, org_id, "alice")
        assert conn.execute(
            "SELECT profile_id FROM users WHERE id = ?", (alice,)
        ).fetchone()[0] == alice
        conn.execute(
            """
            INSERT INTO sessions (id, user_id, token_hash, expires_at, idp)
            VALUES (?, ?, ?, ?, ?)
            """,
            ("session-a1", alice, "hash-a1", "2099-01-01T00:00:00Z", "local"),
        )

        lifecycle.freeze_user(conn, alice)

        # The lock is the SQL: sessions revoked, user disabled — no filesystem.
        assert conn.execute(
            "SELECT status FROM users WHERE id = ?", (alice,)
        ).fetchone()[0] == "disabled"
        assert conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE user_id = ?", (alice,)
        ).fetchone()[0] == 0

        lifecycle.resume_user(conn, alice)

        assert conn.execute(
            "SELECT status FROM users WHERE id = ?", (alice,)
        ).fetchone()[0] == "active"


def test_default_adapter_follows_hermes_availability(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import control_plane.profiles as profiles_module

    assert isinstance(default_profile_adapter(), HermesProfileAdapter)

    monkeypatch.setattr(profiles_module, "_HERMES_PROFILE_API", None)
    assert isinstance(default_profile_adapter(), RegistryProfileAdapter)

    monkeypatch.setattr(profiles_module, "_HERMES_PROFILE_API", object())
    assert isinstance(default_profile_adapter(), HermesProfileAdapter)
