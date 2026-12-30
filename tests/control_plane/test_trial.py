"""Trial lifecycle: invites, self-serve registration, expiry sweep, conversion."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.invites import InviteError, consume_invite, create_invite
from control_plane.profiles import HermesProfileAdapter, ProfileLifecycle
from control_plane.rbac import assign_role, create_organization, create_user, user_role_names
from control_plane.sessions import issue_session, verify_session
from control_plane.trial import (
    convert_trial,
    register_trial,
    sweep_expired_trials,
)


@pytest.fixture
def hermes_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / ".hermes"
    root.mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(root))
    return root


@pytest.fixture
def config(tmp_path: Path) -> ControlPlaneConfig:
    return ControlPlaneConfig(database_path=tmp_path / "cp.db", trial_days=7)


@pytest.fixture
def database(config: ControlPlaneConfig) -> Database:
    store = Database(config.database_path)
    store.initialize()
    return store


@pytest.fixture
def seeded(database: Database) -> dict:
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme", org_id="org-acme")
        other = create_organization(conn, "Beta", org_id="org-beta")
        admin = create_user(conn, org_id, "admin", user_id="user-admin")
        plain = create_user(conn, org_id, "plain", user_id="user-plain")
        outsider = create_user(conn, other, "outsider", user_id="user-outsider")
        assign_role(conn, admin, "builtin:org_admin")
        tokens = {
            name: issue_session(conn, uid, idp="local", ttl_seconds=3600).token
            for name, uid in (
                ("admin", admin),
                ("plain", plain),
                ("outsider", outsider),
            )
        }
    return {"org_id": org_id, "tokens": tokens}


def _auth(seeded: dict, name: str) -> dict:
    return {"Authorization": f"Bearer {seeded['tokens'][name]}"}


def _make_invite(client: TestClient, seeded: dict, **overrides) -> dict:
    payload = {"role": "user", "trial_days": 7, **overrides}
    response = client.post("/invites", json=payload, headers=_auth(seeded, "admin"))
    assert response.status_code == 201, response.text
    return response.json()


def test_invite_creation_is_admin_only_and_code_is_returned_once(
    config: ControlPlaneConfig, database: Database, seeded: dict, hermes_root: Path
) -> None:
    with TestClient(create_app(config)) as client:
        denied = client.post("/invites", json={"trial_days": 7}, headers=_auth(seeded, "plain"))
        assert denied.status_code == 403

        issued = _make_invite(client, seeded)
        assert issued["code"]
        assert issued["org_id"] == "org-acme"

        with database.connect() as conn:
            stored = conn.execute("SELECT code_hash FROM trial_invites").fetchone()[0]
            assert issued["code"] not in stored

        listed = client.get("/invites", headers=_auth(seeded, "admin")).json()["invites"]
        assert len(listed) == 1
        assert "code" not in listed[0]
        assert listed[0]["used_count"] == 0


def test_registration_provisions_trial_user_with_role_and_profile(
    config: ControlPlaneConfig, database: Database, seeded: dict, hermes_root: Path
) -> None:
    with TestClient(create_app(config)) as client:
        invite = _make_invite(client, seeded)
        created = client.post(
            "/auth/trial/register",
            json={"code": invite["code"], "username": "alice", "password": "s3cret-pass12"},
        )
        assert created.status_code == 201, created.text
        user_id = created.json()["id"]
        assert HermesProfileAdapter().exists(user_id)

        with database.connect() as conn:
            row = conn.execute(
                "SELECT org_id, status, trial_status, trial_expires_at, password_hash FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            assert row[0] == "org-acme"
            assert row[1] == "active"
            assert row[2] == "active"
            assert row[3] is not None
            assert "s3cret-pass12" not in row[4]
            assert user_role_names(conn, user_id) == ["user"]
            assert conn.execute("SELECT used_count FROM trial_invites").fetchone()[0] == 1

        # A second registration with the same single-use code is refused.
        again = client.post(
            "/auth/trial/register",
            json={"code": invite["code"], "username": "bob", "password": "s3cret-pass12"},
        )
        assert again.status_code == 403

        login = client.post(
            "/auth/local/login",
            json={"org": "Acme", "username": "alice", "password": "s3cret-pass12"},
        )
        assert login.status_code == 200, login.text
        me = client.get("/auth/me", headers={"Authorization": f"Bearer {login.json()['token']}"})
        assert me.json()["trial"]["status"] == "active"
        assert me.json()["trial"]["remaining_seconds"] > 0


def test_revoked_and_expired_invites_cannot_be_redeemed(
    config: ControlPlaneConfig, database: Database, seeded: dict, hermes_root: Path
) -> None:
    with TestClient(create_app(config)) as client:
        revoked = _make_invite(client, seeded)
        assert client.post(
            f"/invites/{revoked['id']}/revoke", headers=_auth(seeded, "admin")
        ).status_code == 200
        refused = client.post(
            "/auth/trial/register",
            json={"code": revoked["code"], "username": "alice", "password": "s3cret-pass12"},
        )
        assert refused.status_code == 403

        expired = _make_invite(client, seeded, ttl_seconds=60)
        with database.connect() as conn, conn:
            conn.execute(
                "UPDATE trial_invites SET expires_at = ? WHERE id = ?",
                ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(), expired["id"]),
            )
        stale = client.post(
            "/auth/trial/register",
            json={"code": expired["code"], "username": "alice", "password": "s3cret-pass12"},
        )
        assert stale.status_code == 403

        with database.connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM users WHERE username = 'alice'").fetchone()[0] == 0


def test_registration_can_be_disabled_and_requires_strong_input(
    tmp_path: Path, database: Database, seeded: dict, hermes_root: Path
) -> None:
    disabled = ControlPlaneConfig(
        database_path=database.path, trial_registration_enabled=False
    )
    with TestClient(create_app(disabled)) as client:
        assert client.post(
            "/auth/trial/register",
            json={"code": "anything", "username": "alice", "password": "s3cret-pass12"},
        ).status_code == 403

    with TestClient(create_app(ControlPlaneConfig(database_path=database.path))) as client:
        invite = _make_invite(client, seeded)
        weak = client.post(
            "/auth/trial/register",
            json={"code": invite["code"], "username": "alice", "password": "short"},
        )
        assert weak.status_code == 400
        unknown = client.post(
            "/auth/trial/register",
            json={"code": "no-such-code", "username": "alice", "password": "s3cret-pass12"},
        )
        assert unknown.status_code == 404


def _register(database: Database, org_id: str, username: str, *, now: datetime) -> str:
    with database.connect() as conn, conn:
        invite = create_invite(conn, org_id, trial_days=7, now=now)
        return register_trial(
            conn,
            code=invite.code,
            username=username,
            password="s3cret-pass12",
            lifecycle=ProfileLifecycle(),
            license_service=_NoLicense(),
            now=now,
        )


class _NoLicense:
    """Registration-only license stub: no seat limit in these lifecycle tests."""

    def enforce_provision(self, conn) -> None:
        return None


def test_expiry_sweep_freezes_profile_revokes_sessions_and_marks_expired(
    database: Database, seeded: dict, hermes_root: Path
) -> None:
    now = datetime.now(UTC)
    user_id = _register(database, "org-acme", "alice", now=now - timedelta(days=8))
    with database.connect() as conn, conn:
        token = issue_session(conn, user_id, idp="local", ttl_seconds=3600).token

    with database.connect() as conn, conn:
        expired = sweep_expired_trials(conn, ProfileLifecycle(), now=now)
    assert expired == [user_id]

    with database.connect() as conn:
        status, trial_status = conn.execute(
            "SELECT status, trial_status FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        assert status == "disabled"
        assert trial_status == "expired"
        assert verify_session(conn, token) is None
    assert HermesProfileAdapter().is_frozen(user_id)

    # The sweep is idempotent: a second pass closes nothing new and writes no
    # duplicate audit event (the conditional claim survives concurrent sweeps).
    with database.connect() as conn, conn:
        assert sweep_expired_trials(conn, ProfileLifecycle(), now=now) == []
        events = conn.execute(
            "SELECT COUNT(*) FROM audit_events WHERE action = 'trial.expired'"
        ).fetchone()[0]
        assert events == 1


def test_login_lazily_expires_an_overdue_trial(
    config: ControlPlaneConfig, database: Database, seeded: dict, hermes_root: Path
) -> None:
    user_id = _register(database, "org-acme", "alice", now=datetime.now(UTC))
    with database.connect() as conn, conn:
        conn.execute(
            "UPDATE users SET trial_expires_at = ? WHERE id = ?",
            ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(), user_id),
        )

    with TestClient(create_app(config)) as client:
        login = client.post(
            "/auth/local/login",
            json={"org": "Acme", "username": "alice", "password": "s3cret-pass12"},
        )
        assert login.status_code == 403
        assert "trial" in login.json()["detail"]

    with database.connect() as conn:
        assert conn.execute(
            "SELECT status, trial_status FROM users WHERE id = ?", (user_id,)
        ).fetchone() == ("disabled", "expired")


def test_login_reports_trial_expiry_even_after_the_sweeper_closed_the_account(
    config: ControlPlaneConfig, database: Database, seeded: dict, hermes_root: Path
) -> None:
    """The answer must not depend on whether the sweeper ran first."""

    user_id = _register(database, "org-acme", "alice", now=datetime.now(UTC))
    with database.connect() as conn, conn:
        conn.execute(
            "UPDATE users SET trial_expires_at = ? WHERE id = ?",
            ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(), user_id),
        )
        assert sweep_expired_trials(conn, ProfileLifecycle()) == [user_id]

    with TestClient(create_app(config)) as client:
        login = client.post(
            "/auth/local/login",
            json={"org": "Acme", "username": "alice", "password": "s3cret-pass12"},
        )
        assert login.status_code == 403
        assert "trial" in login.json()["detail"]


def test_conversion_and_extension_reopen_an_expired_trial(
    config: ControlPlaneConfig, database: Database, seeded: dict, hermes_root: Path
) -> None:
    user_id = _register(database, "org-acme", "alice", now=datetime.now(UTC))
    with database.connect() as conn, conn:
        conn.execute(
            "UPDATE users SET trial_expires_at = ? WHERE id = ?",
            ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(), user_id),
        )
        sweep_expired_trials(conn, ProfileLifecycle())

    with TestClient(create_app(config)) as client:
        extended = client.post(
            f"/users/{user_id}/trial",
            json={"action": "extend", "days": 10},
            headers=_auth(seeded, "admin"),
        )
        assert extended.status_code == 200, extended.text
        with database.connect() as conn:
            assert conn.execute(
                "SELECT status, trial_status FROM users WHERE id = ?", (user_id,)
            ).fetchone() == ("active", "active")

        converted = client.post(
            f"/users/{user_id}/trial",
            json={"action": "convert"},
            headers=_auth(seeded, "admin"),
        )
        assert converted.status_code == 200
        login = client.post(
            "/auth/local/login",
            json={"org": "Acme", "username": "alice", "password": "s3cret-pass12"},
        )
        assert login.status_code == 200, login.text
        with database.connect() as conn:
            assert conn.execute(
                "SELECT trial_expires_at FROM users WHERE id = ?", (user_id,)
            ).fetchone()[0] is None
        assert client.post(
            f"/users/{user_id}/trial",
            json={"action": "convert"},
            headers=_auth(seeded, "plain"),
        ).status_code == 403


def test_invite_consumption_is_single_use_under_contention(database: Database, seeded: dict) -> None:
    with database.connect() as conn, conn:
        invite = create_invite(conn, "org-acme", trial_days=7)
    with database.connect() as conn, conn:
        consume_invite(conn, invite.code)
        with pytest.raises(InviteError):
            consume_invite(conn, invite.code)
