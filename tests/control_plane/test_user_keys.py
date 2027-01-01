"""User API keys (W25): issue/verify/revoke and the unified auth path."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.audit import search_events
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session
from control_plane.user_keys import (
    DEFAULT_TTL_SECONDS,
    MAX_TTL_SECONDS,
    UserKeyError,
    issue_user_key,
    list_org_user_keys,
    list_user_keys,
    revoke_org_user_key,
    revoke_user_key,
    verify_user_key,
)


@pytest.fixture
def database(tmp_path: Path) -> Database:
    store = Database(tmp_path / "control-plane.db")
    store.initialize()
    with store.connect() as conn, conn:
        create_organization(conn, "Acme", org_id="org-acme")
        create_organization(conn, "Beta", org_id="org-beta")
        create_user(conn, "org-acme", "alice", user_id="user-alice")
        create_user(conn, "org-acme", "admin", user_id="user-admin")
        create_user(conn, "org-beta", "mallory", user_id="user-mallory")
    return store


def test_issue_verify_and_usage_counters(database: Database) -> None:
    now = datetime(2026, 12, 31, 4, 0, tzinfo=UTC)
    with database.connect() as conn, conn:
        issued = issue_user_key(
            conn, org_id="org-acme", user_id="user-alice",
            name="ci-runner", now=now,
        )
    assert issued.token.startswith("usr_")
    assert "…" not in issued.token
    assert issued.expires_at == now + timedelta(seconds=DEFAULT_TTL_SECONDS)

    with database.connect() as conn:
        stored = conn.execute(
            "SELECT token_hash, key_hint FROM user_api_keys WHERE id = ?",
            (issued.key_id,),
        ).fetchone()
        assert stored[0] != issued.token  # digest, never plaintext
        assert stored[1] == issued.token[-4:]

    with database.connect() as conn, conn:
        row = verify_user_key(conn, issued.token, now=now)
        assert row is not None
        # Session-shaped: (id, user_id, expires_at, idp, status, org_id, username).
        assert row[0] == issued.key_id
        assert row[1] == "user-alice"
        assert row[3] == "api_key"
        assert row[4] == "active"
        assert row[5] == "org-acme"
        assert row[6] == "alice"
    with database.connect() as conn:
        counter = conn.execute(
            "SELECT use_count FROM user_api_keys WHERE id = ?", (issued.key_id,)
        ).fetchone()
        assert counter[0] == 1


def test_verify_rejects_expired_revoked_and_disabled(database: Database) -> None:
    now = datetime(2026, 12, 31, 4, 0, tzinfo=UTC)
    with database.connect() as conn, conn:
        short = issue_user_key(
            conn, org_id="org-acme", user_id="user-alice",
            name="short-lived", ttl_seconds=60, now=now,
        )
    with database.connect() as conn:
        assert (
            verify_user_key(conn, short.token, now=now + timedelta(seconds=61))
            is None
        )
        assert verify_user_key(conn, "usr_not-a-real-key", now=now) is None
        assert verify_user_key(conn, "agt_session-shaped-token", now=now) is None

    with database.connect() as conn, conn:
        revoked = issue_user_key(
            conn, org_id="org-acme", user_id="user-alice", name="doomed", now=now,
        )
        assert revoke_user_key(
            conn, org_id="org-acme", user_id="user-alice", key_id=revoked.key_id
        )
        assert not revoke_user_key(
            conn, org_id="org-acme", user_id="user-alice", key_id=revoked.key_id
        )
        # Another user cannot revoke someone else's key.
        assert not revoke_user_key(
            conn, org_id="org-acme", user_id="user-admin", key_id=revoked.key_id
        )
    with database.connect() as conn:
        assert verify_user_key(conn, revoked.token, now=now) is None

    # A disabled owner kills their keys on the very next request.
    with database.connect() as conn, conn:
        disabled_owner = issue_user_key(
            conn, org_id="org-acme", user_id="user-alice", name="locked-out", now=now,
        )
        conn.execute(
            "UPDATE users SET status = 'disabled' WHERE id = 'user-alice'"
        )
    with database.connect() as conn:
        assert verify_user_key(conn, disabled_owner.token, now=now) is None


def test_issue_validates_name_ttl_and_owner(database: Database) -> None:
    with database.connect() as conn, conn:
        with pytest.raises(UserKeyError, match="name must not be empty"):
            issue_user_key(conn, org_id="org-acme", user_id="user-alice", name="  ")
        with pytest.raises(UserKeyError, match="90 days is the ceiling"):
            issue_user_key(
                conn, org_id="org-acme", user_id="user-alice",
                name="too-long", ttl_seconds=MAX_TTL_SECONDS + 1,
            )
        with pytest.raises(UserKeyError, match="not found or not active"):
            issue_user_key(
                conn, org_id="org-acme", user_id="user-mallory", name="cross-org"
            )
        # The audit trail records the issued key.
        issued = issue_user_key(
            conn, org_id="org-acme", user_id="user-alice", name="audited"
        )
        events = search_events(conn, action="user_key.issued")
        assert any(event["target"] == issued.key_id for event in events)
        assert all("token" not in json_value(event) for event in events)


def json_value(event: dict) -> dict:
    return event["detail"] if isinstance(event.get("detail"), dict) else {}


def test_api_keys_route_through_the_unified_auth_path(
    database: Database, tmp_path: Path
) -> None:
    """The key reaches real endpoints via authenticated_user — /auth/me
    answers with the api_key marker, list stays plaintext-free, revoke
    turns every future call into 401."""

    config = ControlPlaneConfig(database_path=tmp_path / "cp.db")
    fresh = Database(config.database_path)
    fresh.initialize()
    with fresh.connect() as conn, conn:
        create_organization(conn, "Acme", org_id="org-acme")
        create_user(conn, "org-acme", "alice", user_id="user-alice")
        session = issue_session(
            conn, "user-alice", idp="local", ttl_seconds=3600
        ).token

    with TestClient(create_app(config)) as client:
        created = client.post(
            "/auth/keys",
            json={"name": "nightly-job", "ttl_seconds": 86400},
            headers={"Authorization": f"Bearer {session}"},
        )
        assert created.status_code == 201, created.text
        key = created.json()["token"]
        assert key.startswith("usr_")

        # The key itself authenticates /auth/me and its own management API.
        me = client.get("/auth/keys", headers={"Authorization": f"Bearer {key}"})
        assert me.status_code == 200
        assert me.json()["keys"][0]["name"] == "nightly-job"
        assert "token" not in me.json()["keys"][0]

        profile = client.get("/auth/me", headers={"Authorization": f"Bearer {key}"})
        assert profile.status_code == 200
        assert profile.json()["idp"] == "api_key"
        assert profile.json()["username"] == "alice"

        # A plain user endpoint (not just auth ones) accepts the key too.
        quota = client.get("/quota/me", headers={"Authorization": f"Bearer {key}"})
        assert quota.status_code == 200

        revoked = client.post(
            f"/auth/keys/{created.json()['id']}/revoke",
            headers={"Authorization": f"Bearer {key}"},
        )
        assert revoked.status_code == 200
        dead = client.get("/auth/keys", headers={"Authorization": f"Bearer {key}"})
        assert dead.status_code == 401

        # Another user's key never manages a foreign list.
        with fresh.connect() as conn, conn:
            mallory_session = issue_session(
                conn, "user-alice", idp="local", ttl_seconds=3600
            ).token
        second = client.post(
            "/auth/keys", json={"name": "mine"},
            headers={"Authorization": f"Bearer {mallory_session}"},
        )
        foreign = client.post(
            f"/auth/keys/{created.json()['id']}/revoke",
            headers={"Authorization": f"Bearer {second.json()['token']}"},
        )
        # Alice's key was already revoked by herself; Mallory's revoke of
        # Alice's id is a 404 (not found among HER keys).
        assert foreign.status_code == 404


def test_admin_governance_view_and_revoke(
    database: Database, tmp_path: Path
) -> None:
    """W26: users.manage sees the whole org's keys and can kill any of them;
    the audit actor is the ADMIN, and the dead key 401s immediately."""

    config = ControlPlaneConfig(database_path=tmp_path / "cp.db")
    fresh = Database(config.database_path)
    fresh.initialize()
    with fresh.connect() as conn, conn:
        create_organization(conn, "Acme", org_id="org-acme")
        create_user(conn, "org-acme", "alice", user_id="user-alice")
        create_user(conn, "org-acme", "bob", user_id="user-bob")
        assign_role(conn, "user-alice", "builtin:org_admin")
        admin_session = issue_session(
            conn, "user-alice", idp="local", ttl_seconds=3600
        ).token
        bob_session = issue_session(
            conn, "user-bob", idp="local", ttl_seconds=3600
        ).token

    with TestClient(create_app(config)) as client:
        bob_key = client.post(
            "/auth/keys", json={"name": "bob-ci"},
            headers={"Authorization": f"Bearer {bob_session}"},
        ).json()

        listed = client.get(
            "/admin/user-keys", headers={"Authorization": f"Bearer {admin_session}"}
        )
        assert listed.status_code == 200
        rows = {row["name"]: row for row in listed.json()["keys"]}
        assert "bob-ci" in rows
        assert rows["bob-ci"]["username"] == "bob"  # owner's name, not just id
        assert all("token" not in row for row in listed.json()["keys"])

        revoked = client.post(
            f"/admin/user-keys/{bob_key['id']}/revoke",
            headers={"Authorization": f"Bearer {admin_session}"},
        )
        assert revoked.status_code == 200
        assert revoked.json()["owner_id"] == "user-bob"

        dead = client.get(
            "/usage/me", headers={"Authorization": f"Bearer {bob_key['token']}"}
        )
        assert dead.status_code == 401

        # The audit trail names the ADMIN as the revoker.
        with fresh.connect() as conn:
            events = search_events(conn, action="user_key.revoked")
            assert events and events[0]["actor_id"] == "user-alice"
            assert events[0]["detail"]["owner_id"] == "user-bob"
            assert events[0]["detail"]["via"] == "admin"

        # An unknown key id is a 404, not a silent success.
        missing = client.post(
            "/admin/user-keys/usrk_missing/revoke",
            headers={"Authorization": f"Bearer {admin_session}"},
        )
        assert missing.status_code == 404


def test_org_key_view_requires_users_manage(
    database: Database, tmp_path: Path
) -> None:
    config = ControlPlaneConfig(database_path=tmp_path / "cp2.db")
    fresh = Database(config.database_path)
    fresh.initialize()
    with fresh.connect() as conn, conn:
        create_organization(conn, "Acme", org_id="org-acme")
        create_user(conn, "org-acme", "plain", user_id="user-plain")
        plain_session = issue_session(
            conn, "user-plain", idp="local", ttl_seconds=3600
        ).token

    with TestClient(create_app(config)) as client:
        denied = client.get(
            "/admin/user-keys", headers={"Authorization": f"Bearer {plain_session}"}
        )
        assert denied.status_code == 403
        assert "users.manage" in denied.json()["detail"]
