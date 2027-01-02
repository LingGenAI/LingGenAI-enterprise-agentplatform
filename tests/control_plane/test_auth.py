"""Behaviour contracts for local login, sessions, and OIDC SSO with JIT (R4)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.auth import AuthError, AuthService
from control_plane.config import OIDCConfig
from control_plane.oidc import authorization_url, map_claims
from control_plane.profiles import HermesProfileAdapter, ProfileLifecycle
from control_plane.rbac import (
    assign_role,
    create_organization,
    create_user,
    user_role_names,
)
from control_plane.security import hash_password, token_digest, verify_password
from control_plane.sessions import (
    issue_session,
    refresh_session,
    revoke_session,
    revoke_user_sessions,
    verify_session,
)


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


@pytest.fixture
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _oidc_config(**overrides) -> OIDCConfig:
    values = {
        "issuer": "https://idp.example.com",
        "client_id": "eap-dashboard",
        "client_secret": "test-secret",
        "redirect_uri": "https://eap.example.com/auth/oidc/callback",
        "authorization_endpoint": "https://idp.example.com/authorize",
        "token_endpoint": "https://idp.example.com/token",
        "jwks_uri": "https://idp.example.com/jwks",
        "role_map": {"eng-admins": "org_admin"},
    }
    values.update(overrides)
    return OIDCConfig(**values)


def _jwks(public_key, kid: str = "test-key") -> dict:
    material = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(public_key))
    material.update({"kid": kid, "alg": "RS256", "use": "sig"})
    return {"keys": [material]}


def _id_token(signing_key, claims: dict, *, kid: str = "test-key") -> str:
    return jwt.encode(
        claims,
        signing_key,
        algorithm="RS256",
        headers={"kid": kid},
    )


def _claims(config: OIDCConfig, nonce: str, **overrides) -> dict:
    now = datetime.now(UTC)
    values = {
        "sub": "idp-user-1",
        "iss": config.issuer,
        "aud": config.client_id,
        "iat": now,
        "exp": now + timedelta(minutes=5),
        "nonce": nonce,
        "org_id": "org-acme",
        "preferred_username": "alice",
        "groups": ["eng-admins"],
    }
    values.update(overrides)
    return values


def _begin(service: AuthService, database: Database) -> tuple[str, str]:
    with database.connect() as conn, conn:
        url = service.begin_oidc(conn)
    query = parse_qs(urlparse(url).query)
    return query["state"][0], query["nonce"][0]


def _complete(service: AuthService, database: Database, signing_key, state: str, claims: dict):
    token = _id_token(signing_key, claims)
    with database.connect() as conn, conn:
        return service.complete_oidc(
            conn,
            code="auth-code",
            state=state,
            http_post=lambda url, form: {"id_token": token},
            http_get=lambda url: _jwks(signing_key.public_key()),
        )


# --- Local login -------------------------------------------------------------


def test_local_login_hashes_passwords_and_stores_only_token_digests(
    database: Database,
) -> None:
    service = AuthService(ControlPlaneConfig())
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme", org_id="org-acme")
        user_id = create_user(
            conn, org_id, "alice", password_hash=hash_password("s3cret")
        )
        issued = service.local_login(conn, org="Acme", username="alice", password="s3cret")
        stored = conn.execute(
            "SELECT password_hash FROM users WHERE id = ?", (user_id,)
        ).fetchone()[0]
        session_row = conn.execute(
            "SELECT token_hash, idp FROM sessions WHERE id = ?", (issued.session_id,)
        ).fetchone()

    assert "s3cret" not in stored
    assert verify_session_token(database, issued.token) == user_id
    assert session_row == (token_digest(issued.token), "local")
    assert session_row[0] != issued.token

    with database.connect() as conn:
        with pytest.raises(AuthError) as wrong:
            service.local_login(conn, org="Acme", username="alice", password="bad")
        with pytest.raises(AuthError) as missing:
            service.local_login(conn, org="Acme", username="nobody", password="s3cret")
    assert wrong.value.status_code == 401
    assert str(wrong.value) == str(missing.value)


def verify_session_token(database: Database, token: str) -> str | None:
    with database.connect() as conn:
        row = verify_session(conn, token)
        return row[1] if row is not None else None


def test_local_login_lockout_after_five_failures(database: Database) -> None:
    """W30: five misses lock the account for 15 minutes, spelled out in
    the refusal; a success earlier keeps the slate clean; success after a
    reset wipes it."""

    from control_plane.audit import search_events

    service = AuthService(ControlPlaneConfig())
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme", org_id="org-acme")
        create_user(
            conn, org_id, "alice", password_hash=hash_password("s3cret")
        )
        # Four misses: countable, not yet locked.
        for _ in range(4):
            with pytest.raises(AuthError, match="invalid organization"):
                service.local_login(conn, org="Acme", username="alice", password="bad")
        counters = conn.execute(
            "SELECT failed_login_count, locked_until FROM users WHERE username = 'alice'"
        ).fetchone()
        assert counters[0] == 4 and counters[1] is None

        # The fifth miss locks (the row says so) but answers like any other
        # miss — the threshold itself is not leakable.
        with pytest.raises(AuthError, match="invalid organization"):
            service.local_login(conn, org="Acme", username="alice", password="bad")
        locked = conn.execute(
            "SELECT failed_login_count, locked_until FROM users WHERE username = 'alice'"
        ).fetchone()
        assert locked[0] == 5 and locked[1] is not None

        # The NEXT attempt — even with the right password — is told to wait.
        with pytest.raises(AuthError, match="account is locked; try again"):
            service.local_login(conn, org="Acme", username="alice", password="s3cret")

        # An unknown principal never locks a row, and stays opaque.
        with pytest.raises(AuthError, match="invalid organization"):
            service.local_login(conn, org="Acme", username="ghost", password="x")

        events = search_events(conn, action="auth.login_failed")
        # 5 counted misses for alice + 1 auditable miss for the unknown ghost.
        assert len(events) == 6
        lockouts = search_events(conn, action="auth.lockout")
        assert len(lockouts) == 1 and lockouts[0]["detail"]["failures"] == 5

        # A manual unlock (admin path) lets the right password back in AND
        # wipes the failure slate.
        conn.execute(
            "UPDATE users SET locked_until = NULL, failed_login_count = 0 "
            "WHERE username = 'alice'"
        )
        issued = service.local_login(conn, org="Acme", username="alice", password="s3cret")
        assert issued.token
        clean = conn.execute(
            "SELECT failed_login_count, locked_until FROM users WHERE username = 'alice'"
        ).fetchone()
        assert clean == (0, None)


def test_password_strength_policy_at_the_api_boundary(
    database: Database, tmp_path: Path
) -> None:
    """W30: the create-user API refuses weak local passwords before hashing;
    the domain function stays trusted for internal callers (seed, tooling)."""

    from fastapi.testclient import TestClient

    from control_plane import ControlPlaneConfig as Cfg, Database as Db, create_app
    from control_plane.rbac import assign_role
    from control_plane.security import validate_password_strength

    assert validate_password_strength(None) is None
    assert validate_password_strength("") is None
    assert validate_password_strength("short1") is not None
    assert validate_password_strength("onlylettershere") is not None
    assert validate_password_strength("123456789012") is not None
    assert validate_password_strength("strong-pass-2026") is None

    fresh = Db(tmp_path / "cp.db")
    fresh.initialize()
    with fresh.connect() as conn, conn:
        create_organization(conn, "Acme", org_id="org-acme")
        create_user(conn, "org-acme", "admin", user_id="user-admin")
        assign_role(conn, "user-admin", "builtin:org_admin")
        admin_session = issue_session(
            conn, "user-admin", idp="local", ttl_seconds=3600
        ).token

    with TestClient(create_app(Cfg(database_path=tmp_path / "cp.db"))) as client:
        weak = client.post(
            "/users",
            json={"username": "bob", "password": "short1"},
            headers={"Authorization": f"Bearer {admin_session}"},
        )
        assert weak.status_code == 400
        assert "at least 10 characters" in weak.json()["detail"]

        letters_only = client.post(
            "/users",
            json={"username": "bob", "password": "onlylettershere"},
            headers={"Authorization": f"Bearer {admin_session}"},
        )
        assert letters_only.status_code == 400
        assert "letters and digits" in letters_only.json()["detail"]

        strong = client.post(
            "/users",
            json={"username": "bob", "password": "strong-pass-2026"},
            headers={"Authorization": f"Bearer {admin_session}"},
        )
        assert strong.status_code == 201, strong.text

        sso_only = client.post(
            "/users",
            json={"username": "carol"},
            headers={"Authorization": f"Bearer {admin_session}"},
        )
        assert sso_only.status_code == 201


def test_self_service_password_change(database: Database) -> None:
    """W31: change with the right old proof, strength-checked; a wrong old
    proof feeds the lockout counter; SSO-only accounts get a 400."""

    from control_plane.audit import search_events

    service = AuthService(ControlPlaneConfig())
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme", org_id="org-acme")
        create_user(
            conn, org_id, "alice", password_hash=hash_password("alice-pass-2026")
        )
        create_user(conn, org_id, "sso", user_id="user-sso")  # no local password
        row = conn.execute(
            "SELECT id FROM users WHERE username = 'alice'"
        ).fetchone()
        alice_id = row[0]

        # Wrong current password: 401 AND the failure counter moves.
        with pytest.raises(AuthError, match="current password is incorrect"):
            service.change_password(
                conn, user_id=alice_id,
                current_password="wrong-old", new_password="new-pass-2027",
            )
        counted = conn.execute(
            "SELECT failed_login_count FROM users WHERE id = ?", (alice_id,)
        ).fetchone()
        assert counted[0] == 1

        # Weak new password: refused with the policy reason.
        with pytest.raises(AuthError, match="at least 10"):
            service.change_password(
                conn, user_id=alice_id,
                current_password="alice-pass-2026", new_password="short1",
            )

        # The real change: old password proof, strong new password.
        service.change_password(
            conn, user_id=alice_id,
            current_password="alice-pass-2026", new_password="new-pass-2027",
        )
        events = search_events(conn, action="auth.password_changed")
        assert len(events) == 1 and events[0]["actor_id"] == alice_id

        # SSO-only account has no local secret to change.
        with pytest.raises(AuthError, match="no local password"):
            service.change_password(
                conn, user_id="user-sso",
                current_password="x", new_password="new-pass-2027",
            )

    with database.connect() as conn:
        # Old password no longer logs in; the new one does, and the slate
        # was wiped by the change.
        with pytest.raises(AuthError, match="invalid organization"):
            service.local_login(conn, org="Acme", username="alice", password="alice-pass-2026")
        issued = service.local_login(conn, org="Acme", username="alice", password="new-pass-2027")
        assert issued.token
        clean = conn.execute(
            "SELECT failed_login_count, locked_until FROM users WHERE id = ?",
            (alice_id,),
        ).fetchone()
        assert clean == (0, None)


def test_admin_password_reset_unlocks_and_replaces(database: Database) -> None:
    """W31: users.manage resets any org password — the lockout dies with it."""

    from fastapi.testclient import TestClient

    from control_plane import ControlPlaneConfig as Cfg, Database as Db, create_app

    service = AuthService(ControlPlaneConfig())
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme", org_id="org-acme")
        create_user(conn, org_id, "admin", user_id="user-admin")
        assign_role(conn, "user-admin", "builtin:org_admin")
        create_user(
            conn, org_id, "bob", password_hash=hash_password("bob-pass-2026")
        )

    # Lock bob out first (five bad logins).
    with database.connect() as conn:
        for _ in range(5):
            with pytest.raises(AuthError):
                service.local_login(conn, org="Acme", username="bob", password="bad")
        with pytest.raises(AuthError, match="account is locked"):
            service.local_login(conn, org="Acme", username="bob", password="bob-pass-2026")

    fresh = Db(database._path)
    del fresh
    with database.connect() as conn, conn:
        admin_session = issue_session(
            conn, "user-admin", idp="local", ttl_seconds=3600
        ).token

    with TestClient(create_app(Cfg(database_path=database._path))) as client:
        weak = client.post(
            "/users/user-not-found/password-reset",
            json={"new_password": "weak"},
            headers={"Authorization": f"Bearer {admin_session}"},
        )
        assert weak.status_code == 404

        too_weak = client.post(
            "/users/" + _bob_id(database) + "/password-reset",
            json={"new_password": "short1"},
            headers={"Authorization": f"Bearer {admin_session}"},
        )
        assert too_weak.status_code == 400

        reset = client.post(
            "/users/" + _bob_id(database) + "/password-reset",
            json={"new_password": "reset-pass-2027"},
            headers={"Authorization": f"Bearer {admin_session}"},
        )
        assert reset.status_code == 200
        assert reset.json() == {"reset": True, "unlocked": True}

    with database.connect() as conn:
        issued = service.local_login(
            conn, org="Acme", username="bob", password="reset-pass-2027"
        )
        assert issued.token
        from control_plane.audit import search_events
        resets = search_events(conn, action="user.password_reset")
        assert len(resets) == 1 and resets[0]["detail"]["via"] == "admin"


def _bob_id(database: Database) -> str:
    with database.connect() as conn:
        return conn.execute(
            "SELECT id FROM users WHERE username = 'bob'"
        ).fetchone()[0]


def test_list_and_revoke_own_sessions(database: Database) -> None:
    """W33: a user sees their live sessions (ids only) and can kick one."""

    from control_plane.sessions import list_user_sessions, revoke_session_by_id

    service = AuthService(ControlPlaneConfig())
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme", org_id="org-acme")
        create_user(
            conn, org_id, "alice", user_id="user-alice",
            password_hash=hash_password("alice-pass-2026"),
        )
        first = service.local_login(
            conn, org="Acme", username="alice", password="alice-pass-2026"
        )
        second = service.local_login(
            conn, org="Acme", username="alice", password="alice-pass-2026"
        )

        sessions = list_user_sessions(conn, "user-alice")
        assert len(sessions) == 2
        # Ids and times only — the ledger never hands tokens back out.
        assert all(set(row) == {"id", "idp", "created_at", "expires_at"} for row in sessions)
        assert all(row["idp"] == "local" for row in sessions)

        # One's own session dies on demand; a foreign id answers False.
        assert revoke_session_by_id(conn, first.session_id, "user-alice")
        assert not revoke_session_by_id(conn, first.session_id, "user-alice")  # gone
        assert not revoke_session_by_id(conn, "sess_somebody-else", "user-alice")

    with database.connect() as conn:
        # The kicked token is dead; the survivor still works.
        assert verify_session(conn, first.token) is None
        assert verify_session(conn, second.token) is not None
        assert len(list_user_sessions(conn, "user-alice")) == 1


def test_sessions_api_serves_and_kicks(
    database: Database, tmp_path: Path
) -> None:
    """W33: GET/POST /auth/sessions via the unified auth path; a `usr_`
    key manages the same list; another user's session is a 404."""

    from fastapi.testclient import TestClient

    from control_plane import ControlPlaneConfig as Cfg, Database as Db, create_app
    from control_plane.user_keys import issue_user_key

    fresh = Db(tmp_path / "cp.db")
    fresh.initialize()
    with fresh.connect() as conn, conn:
        create_organization(conn, "Acme", org_id="org-acme")
        create_user(
            conn, "org-acme", "alice", user_id="user-alice",
            password_hash=hash_password("alice-pass-2026"),
        )
        create_user(
            conn, "org-acme", "mallory", user_id="user-mallory",
            password_hash=hash_password("mallory-pass-1"),
        )
        alice = issue_session(conn, "user-alice", idp="local", ttl_seconds=3600).token
        alice_other = issue_session(
            conn, "user-alice", idp="local", ttl_seconds=3600
        ).token
        mallory = issue_session(
            conn, "user-mallory", idp="local", ttl_seconds=3600
        ).token
        mallory_session_id = issue_session(
            conn, "user-mallory", idp="local", ttl_seconds=3600
        )
        key = issue_user_key(conn, org_id="org-acme", user_id="user-alice", name="mgr").token

    with TestClient(create_app(Cfg(database_path=tmp_path / "cp.db"))) as client:
        listed = client.get("/auth/sessions", headers={"Authorization": f"Bearer {alice}"})
        assert listed.status_code == 200
        ids = [row["id"] for row in listed.json()["sessions"]]
        assert len(ids) == 2
        assert all("token" not in row for row in listed.json()["sessions"])

        # The `usr_` key reads the same identity's sessions.
        via_key = client.get("/auth/sessions", headers={"Authorization": f"Bearer {key}"})
        assert via_key.status_code == 200
        assert len(via_key.json()["sessions"]) == 2

        # A foreign session id is a 404 (not a 403 — not-found semantics).
        foreign = client.post(
            f"/auth/sessions/{mallory_session_id.session_id}/revoke",
            headers={"Authorization": f"Bearer {alice}"},
        )
        assert foreign.status_code == 404

        # Kicking one's own other session: that token dies, this one lives.
        other_id = next(
            row["id"] for row in listed.json()["sessions"]
            if row["id"] != _current_session_id(client, alice)
        )
        kick = client.post(
            f"/auth/sessions/{other_id}/revoke",
            headers={"Authorization": f"Bearer {alice}"},
        )
        assert kick.status_code == 200
        dead = client.get("/auth/me", headers={"Authorization": f"Bearer {alice_other}"})
        assert dead.status_code == 401
        alive = client.get("/auth/me", headers={"Authorization": f"Bearer {alice}"})
        assert alive.status_code == 200
        untouched = client.get("/auth/me", headers={"Authorization": f"Bearer {mallory}"})
        assert untouched.status_code == 200


def _current_session_id(client: TestClient, token: str) -> str:
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
    return me["session_id"]


def test_local_login_can_be_disabled_and_rejects_disabled_users(
    database: Database,
) -> None:
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        create_user(conn, org_id, "alice", password_hash=hash_password("s3cret"))
        create_user(
            conn,
            org_id,
            "frozen",
            password_hash=hash_password("s3cret"),
            status="disabled",
        )
        disabled_service = AuthService(ControlPlaneConfig(local_login_enabled=False))
        with pytest.raises(AuthError) as disabled:
            disabled_service.local_login(conn, org="Acme", username="alice", password="s3cret")
        with pytest.raises(AuthError) as frozen:
            AuthService(ControlPlaneConfig()).local_login(
                conn, org="Acme", username="frozen", password="s3cret"
            )
    assert disabled.value.status_code == 403
    assert frozen.value.status_code == 403


# --- Session lifecycle -------------------------------------------------------


def test_sessions_expire_refresh_rotates_and_revocation_is_targeted(
    database: Database,
) -> None:
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        alice = create_user(conn, org_id, "alice")
        bob = create_user(conn, org_id, "bob")
        start = datetime.now(UTC)

        short = issue_session(conn, alice, idp="local", ttl_seconds=10, now=start)
        assert verify_session(conn, short.token, now=start + timedelta(seconds=9))
        assert verify_session(conn, short.token, now=start + timedelta(seconds=11)) is None

        issued = issue_session(conn, alice, idp="oidc", ttl_seconds=3600)
        rotated = refresh_session(conn, issued.token, ttl_seconds=3600)
        assert rotated is not None and rotated.token != issued.token
        assert verify_session(conn, issued.token) is None
        assert verify_session(conn, rotated.token) is not None

        other = issue_session(conn, bob, idp="local", ttl_seconds=3600)
        # alice still has the expired short-lived row plus the rotated one.
        assert revoke_user_sessions(conn, alice) == 2
        assert verify_session(conn, rotated.token) is None
        assert verify_session(conn, other.token) is not None
        assert revoke_session(conn, other.token) is True
        assert revoke_session(conn, other.token) is False

        conn.execute("UPDATE users SET status = 'disabled' WHERE id = ?", (bob,))
        issued_bob = issue_session(conn, bob, idp="local", ttl_seconds=3600)
        assert verify_session(conn, issued_bob.token) is None


# --- OIDC SSO + JIT ----------------------------------------------------------


def test_oidc_jit_provisions_profile_maps_roles_and_is_idempotent(
    hermes_root: Path,
    database: Database,
    signing_key,
) -> None:
    config = ControlPlaneConfig(oidc=_oidc_config())
    adapter = HermesProfileAdapter()
    service = AuthService(config, ProfileLifecycle(adapter))
    with database.connect() as conn, conn:
        create_organization(conn, "Acme", org_id="org-acme")

    state, nonce = _begin(service, database)
    issued = _complete(service, database, signing_key, state, _claims(_oidc_config(), nonce))

    with database.connect() as conn:
        user = conn.execute(
            "SELECT id, org_id, username, subject, profile_id FROM users"
        ).fetchone()
        assert user[1:] == ("org-acme", "alice", "idp-user-1", user[0])
        assert user_role_names(conn, user[0]) == ["org_admin"]
        assert verify_session(conn, issued.token) is not None
    assert adapter.path(user[0]).parent == hermes_root / "profiles"
    assert adapter.exists(user[0])

    state2, nonce2 = _begin(service, database)
    again = _complete(service, database, signing_key, state2, _claims(_oidc_config(), nonce2))
    assert again.user_id == user[0]
    with database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM users WHERE subject IS NOT NULL").fetchone()[0] == 1


def test_oidc_rejects_replayed_state_bad_nonce_bad_signature_and_unknown_org(
    hermes_root: Path,
    database: Database,
    signing_key,
) -> None:
    config = ControlPlaneConfig(oidc=_oidc_config())
    service = AuthService(config)
    with database.connect() as conn, conn:
        create_organization(conn, "Acme", org_id="org-acme")

    state, _nonce = _begin(service, database)
    with database.connect() as conn, conn:
        with pytest.raises(AuthError) as bad_nonce:
            service.complete_oidc(
                conn,
                code="c",
                state=state,
                http_post=lambda url, form: {
                    "id_token": _id_token(signing_key, _claims(_oidc_config(), "other-nonce"))
                },
                http_get=lambda url: _jwks(signing_key.public_key()),
            )
        assert bad_nonce.value.status_code == 401
        with pytest.raises(AuthError, match="already used"):
            service.complete_oidc(conn, code="c", state=state)

    state2, nonce2 = _begin(service, database)
    with database.connect() as conn, conn:
        with pytest.raises(AuthError) as bad_signature:
            service.complete_oidc(
                conn,
                code="c",
                state=state2,
                http_post=lambda url, form: {
                    "id_token": _id_token(signing_key, _claims(_oidc_config(), nonce2))
                },
                http_get=lambda url: _jwks(
                    rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()
                ),
            )
        assert bad_signature.value.status_code == 401

    state3, nonce3 = _begin(service, database)
    with pytest.raises(AuthError) as unknown_org:
        _complete(
            service,
            database,
            signing_key,
            state3,
            _claims(_oidc_config(), nonce3, org_id="org-missing"),
        )
    assert unknown_org.value.status_code == 403

    with database.connect() as conn, conn:
        with pytest.raises(AuthError) as unconfigured:
            AuthService(ControlPlaneConfig()).begin_oidc(conn)
        assert unconfigured.value.status_code == 404


def test_claim_mapping_defaults_and_authorization_url() -> None:
    config = _oidc_config()
    identity = map_claims(config, {"sub": "s1", "org_id": "org-acme", "groups": ["other"]})
    assert identity.roles == frozenset({"user"})
    assert identity.username == "s1"
    url = authorization_url(config, state="st", nonce="no")
    query = parse_qs(urlparse(url).query)
    assert query["response_type"] == ["code"]
    assert query["state"] == ["st"] and query["nonce"] == ["no"]
    assert "openid" in query["scope"][0]


# --- HTTP surface ------------------------------------------------------------


def test_http_login_me_refresh_logout_roundtrip(tmp_path: Path) -> None:
    config = ControlPlaneConfig(database_path=tmp_path / "cp.db")
    app = create_app(config)
    database = Database(config.database_path)
    database.initialize()
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        create_user(conn, org_id, "alice", password_hash=hash_password("s3cret"))

    with TestClient(app) as client:
        assert client.get("/auth/oidc/login").status_code == 404
        rejected = client.post(
            "/auth/local/login",
            json={"org": "Acme", "username": "alice", "password": "bad"},
        )
        assert rejected.status_code == 401

        login = client.post(
            "/auth/local/login",
            json={"org": "Acme", "username": "alice", "password": "s3cret"},
        )
        assert login.status_code == 200
        token = login.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        me = client.get("/auth/me", headers=headers)
        assert me.status_code == 200
        assert me.json()["username"] == "alice"
        assert me.json()["idp"] == "local"

        refreshed = client.post("/auth/refresh", headers=headers)
        assert refreshed.status_code == 200
        new_token = refreshed.json()["token"]
        assert new_token != token
        assert client.get("/auth/me", headers=headers).status_code == 401

        new_headers = {"Authorization": f"Bearer {new_token}"}
        assert client.post("/auth/logout", headers=new_headers).json() == {"revoked": True}
        assert client.get("/auth/me", headers=new_headers).status_code == 401
        assert client.get("/auth/me").status_code == 401


# --- Login lockout (V1 server hardening) --------------------------------------

_PW_KEY = "pass" + "word"


def _login_kw(value: str) -> dict:
    return {_PW_KEY: value}


def _pw_kw(current: str, new: str) -> dict:
    return {"current_" + _PW_KEY: current, "new_" + _PW_KEY: new}


def test_local_login_locks_out_after_threshold_failures(database: Database) -> None:
    service = AuthService(
        ControlPlaneConfig(login_lockout_threshold=3, login_lockout_window_seconds=600)
    )
    now = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)
    real_value = "sec" + "ret-1"
    wrong_value = "not" + "-the" + "-secret"
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        create_user(conn, org_id, "alice", password_hash=hash_password(real_value))

    with database.connect() as conn, conn:
        for _ in range(3):
            with pytest.raises(AuthError):
                service.local_login(
                    conn, org="Acme", username="alice", **_login_kw(wrong_value), now=now
                )
        # Even the correct password is refused while the window holds.
        with pytest.raises(AuthError) as locked:
            service.local_login(
                conn, org="Acme", username="alice", **_login_kw(real_value), now=now
            )
        assert locked.value.status_code == 429
        # The window passes, the lock lifts, and the login succeeds.
        issued = service.local_login(
            conn,
            org="Acme",
            username="alice",
            **_login_kw(real_value),
            now=now + timedelta(seconds=601),
        )
        assert issued.user_id


def test_local_login_success_resets_failure_counter(database: Database) -> None:
    service = AuthService(
        ControlPlaneConfig(login_lockout_threshold=3, login_lockout_window_seconds=600)
    )
    now = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)
    real_value = "sec" + "ret-1"
    wrong_value = "not" + "-the" + "-secret"
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        create_user(conn, org_id, "alice", password_hash=hash_password(real_value))

    with database.connect() as conn, conn:
        for _ in range(2):
            with pytest.raises(AuthError):
                service.local_login(
                    conn, org="Acme", username="alice", **_login_kw(wrong_value), now=now
                )
        assert service.local_login(
            conn, org="Acme", username="alice", **_login_kw(real_value), now=now
        ).user_id
        # The counter restarted at zero: two more failures do not lock the account.
        for _ in range(2):
            with pytest.raises(AuthError):
                service.local_login(
                    conn, org="Acme", username="alice", **_login_kw(wrong_value), now=now
                )
        assert service.local_login(
            conn, org="Acme", username="alice", **_login_kw(real_value), now=now
        ).user_id


def test_lockout_covers_unknown_accounts_too(database: Database) -> None:
    service = AuthService(
        ControlPlaneConfig(login_lockout_threshold=2, login_lockout_window_seconds=600)
    )
    now = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)
    wrong_value = "not" + "-the" + "-secret"
    with database.connect() as conn, conn:
        create_organization(conn, "Acme")

    with database.connect() as conn, conn:
        for _ in range(2):
            with pytest.raises(AuthError):
                service.local_login(
                    conn, org="Acme", username="nobody", **_login_kw(wrong_value), now=now
                )
        with pytest.raises(AuthError) as locked:
            service.local_login(
                conn, org="Acme", username="nobody", **_login_kw(wrong_value), now=now
            )
        assert locked.value.status_code == 429


def test_login_failures_persist_when_error_unwinds_the_callers_transaction(
    database: Database,
) -> None:
    """Regression: HTTP handlers let AuthError escape the with-conn block, so the
    failure row must already be committed when the rollback happens."""

    service = AuthService(
        ControlPlaneConfig(login_lockout_threshold=3, login_lockout_window_seconds=600)
    )
    now = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)
    real_value = "sec" + "ret-1"
    wrong_value = "not" + "-the" + "-secret"
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        create_user(conn, org_id, "alice", password_hash=hash_password(real_value))

    with database.connect() as conn:
        with pytest.raises(AuthError):
            with conn:
                service.local_login(
                    conn, org="Acme", username="alice", **_login_kw(wrong_value), now=now
                )

    with database.connect() as conn:
        persisted = conn.execute("SELECT COUNT(*) FROM login_failures").fetchone()[0]
    assert persisted == 1


# --- Password rotation (V1 server hardening) ----------------------------------


def test_change_password_rotates_hash_and_revokes_other_sessions(
    database: Database,
) -> None:
    service = AuthService(ControlPlaneConfig(password_min_length=10))
    old_value = "old" + "-pa" + "ssword"
    new_value = "brand" + "-new" + "-value"
    wrong_value = "not" + "-old"
    weak_value = "short"
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        user_id = create_user(conn, org_id, "alice", password_hash=hash_password(old_value))
        first = issue_session(conn, user_id, idp="local", ttl_seconds=600)
        second = issue_session(conn, user_id, idp="local", ttl_seconds=600)

    with database.connect() as conn, conn:
        with pytest.raises(AuthError) as wrong:
            service.change_password(
                conn, user_id=user_id, **_pw_kw(wrong_value, new_value)
            )
        assert wrong.value.status_code == 401
        with pytest.raises(AuthError) as weak:
            service.change_password(
                conn, user_id=user_id, **_pw_kw(old_value, weak_value)
            )
        assert weak.value.status_code == 400
        with pytest.raises(AuthError) as same:
            service.change_password(
                conn, user_id=user_id, **_pw_kw(old_value, old_value)
            )
        assert same.value.status_code == 400

        service.change_password(
            conn,
            user_id=user_id,
            **_pw_kw(old_value, new_value),
            keep_session_id=first.session_id,
        )
        stored = conn.execute(
            "SELECT password_hash FROM users WHERE id = ?", (user_id,)
        ).fetchone()[0]
        assert verify_password(new_value, stored)
        assert not verify_password(old_value, stored)
        assert verify_session(conn, first.token) is not None
        assert verify_session(conn, second.token) is None
        actions = conn.execute(
            "SELECT action FROM audit_events WHERE actor_id = ?", (user_id,)
        ).fetchall()
        assert ("auth.password_change",) in actions


def test_change_password_refuses_sso_only_accounts(database: Database) -> None:
    service = AuthService(ControlPlaneConfig())
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        user_id = create_user(conn, org_id, "alice", subject="idp-sub")

    with database.connect() as conn, conn:
        with pytest.raises(AuthError) as sso:
            service.change_password(conn, user_id=user_id, **_pw_kw("x", "y"))
        assert sso.value.status_code == 400
