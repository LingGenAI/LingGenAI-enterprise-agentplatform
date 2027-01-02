"""Personal access tokens (B7) and personal model credentials (V1.1 increment)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.credentials import (
    CredentialCipher,
    add_credential,
    add_user_credential,
)
from control_plane.model_catalog import create_model
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session
from control_plane.tokens import create_token, verify_pat

UPSTREAM_CHAT = "https://llm.example.com/v1/chat/completions"
CHAT_BODY = {"model": "deepseek-chat", "messages": [{"role": "user", "content": "hello"}]}


@pytest.fixture
def config(tmp_path: Path) -> ControlPlaneConfig:
    return ControlPlaneConfig(
        database_path=tmp_path / "control-plane.db",
        credential_encryption_key=Fernet.generate_key().decode("ascii"),
    )


@pytest.fixture
def database(config: ControlPlaneConfig) -> Database:
    store = Database(config.database_path)
    store.initialize()
    return store


def _response() -> dict:
    return {
        "choices": [{"message": {"role": "assistant", "content": "hi"}}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7},
    }


def _seed(database: Database, config: ControlPlaneConfig) -> dict:
    cipher = CredentialCipher(config.credential_encryption_key)
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        alice = create_user(conn, org_id, "alice")
        bob = create_user(conn, org_id, "bob")
        auditor = create_user(conn, org_id, "auditor")
        assign_role(conn, alice, "builtin:user")
        assign_role(conn, bob, "builtin:user")
        assign_role(conn, auditor, "builtin:auditor")
        add_credential(
            conn,
            cipher,
            org_id=org_id,
            provider="deepseek",
            label="key-0",
            secret="sk-org-0000",
        )
        create_model(
            conn,
            org_id=org_id,
            name="deepseek-chat",
            provider="deepseek",
            upstream_url=UPSTREAM_CHAT,
            upstream_model="deepseek-upstream",
            display_name="DeepSeek Chat",
        )
        sessions = {
            name: issue_session(conn, user_id, idp="local", ttl_seconds=3600).token
            for name, user_id in (("alice", alice), ("bob", bob), ("auditor", auditor))
        }
    return {
        "org_id": org_id,
        "alice": alice,
        "bob": bob,
        "auditor": auditor,
        "sessions": sessions,
    }


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_pat_created_via_api_drives_the_gateway_without_a_session(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    seen: list[tuple[str, dict, dict]] = []

    def transport(url: str, payload: dict, headers: dict) -> dict:
        seen.append((url, payload, headers))
        return _response()

    with TestClient(create_app(config, gateway_transport=transport)) as client:
        created = client.post(
            "/pats",
            json={"name": "my-agent", "expires_in_days": 30},
            headers=_auth(seeded["sessions"]["alice"]),
        )
        assert created.status_code == 201
        body = created.json()
        assert body["token"].startswith("eap_pat_")
        assert body["name"] == "my-agent"
        assert body["scopes"] == ["agent.use"]
        pat = body["token"]

        listed = client.get("/v1/models", headers=_auth(pat))
        assert listed.status_code == 200
        assert [item["id"] for item in listed.json()["data"]] == ["deepseek-chat"]

        chat = client.post(
            "/v1/chat/completions",
            json=CHAT_BODY,
            headers={**_auth(pat), "X-Request-Id": "req-pat-1"},
        )
        assert chat.status_code == 200
        assert chat.json() == _response()
        assert seen[0][2] == {"Authorization": "Bearer sk-org-0000"}

        with database.connect() as conn:
            assert conn.execute("SELECT user_id, model FROM usage_records").fetchone() == (
                seeded["alice"],
                "deepseek-chat",
            )
            last_used = conn.execute(
                "SELECT last_used_at FROM personal_access_tokens"
            ).fetchone()[0]
            assert last_used is not None
            # only the digest is stored, never the plaintext PAT
            digest = conn.execute("SELECT token_hash FROM personal_access_tokens").fetchone()[0]
            assert pat not in digest and len(digest) == 64

        inventory = client.get("/pats", headers=_auth(seeded["sessions"]["alice"])).json()
        assert len(inventory["tokens"]) == 1
        assert "token" not in inventory["tokens"][0]
        assert inventory["tokens"][0]["last_used_at"] is not None


def test_pat_is_gateway_only_and_never_a_management_session(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    with database.connect() as conn, conn:
        issued = create_token(
            conn, user_id=seeded["alice"], org_id=seeded["org_id"], name="agent"
        )
    with TestClient(create_app(config)) as client:
        headers = _auth(issued.token)
        assert client.get("/pats", headers=headers).status_code == 401
        assert client.get("/me/credentials", headers=headers).status_code == 401
        assert client.get("/users", headers=headers).status_code == 401
        assert client.get("/v1/models", headers=headers).status_code == 200


def test_revoked_expired_and_disabled_owner_pats_fail_closed(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    with database.connect() as conn, conn:
        live = create_token(
            conn, user_id=seeded["alice"], org_id=seeded["org_id"], name="live"
        )
        stale = create_token(
            conn,
            user_id=seeded["alice"],
            org_id=seeded["org_id"],
            name="stale",
            now=datetime.now(UTC) - timedelta(days=200),
        )
        bob_pat = create_token(
            conn, user_id=seeded["bob"], org_id=seeded["org_id"], name="bob-agent"
        )

    with TestClient(create_app(config)) as client:
        assert client.get("/v1/models", headers=_auth(stale.token)).status_code == 401
        # another user's token id is a miss; only the owner may revoke
        assert (
            client.post(
                f"/pats/{live.token_id}/revoke", headers=_auth(seeded["sessions"]["bob"])
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/pats/{live.token_id}/revoke", headers=_auth(seeded["sessions"]["alice"])
            ).status_code
            == 200
        )
        assert client.get("/v1/models", headers=_auth(live.token)).status_code == 401
        assert (
            client.post(
                f"/pats/{live.token_id}/revoke", headers=_auth(seeded["sessions"]["alice"])
            ).status_code
            == 404
        )
        # disabling the owner closes the personal agent's access immediately
        assert client.get("/v1/models", headers=_auth(bob_pat.token)).status_code == 200
        with database.connect() as conn, conn:
            conn.execute("UPDATE users SET status = 'disabled' WHERE id = ?", (seeded["bob"],))
        assert client.get("/v1/models", headers=_auth(bob_pat.token)).status_code == 401


def test_pat_api_validates_input_scopes_names_and_audits(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    with TestClient(create_app(config)) as client:
        alice = _auth(seeded["sessions"]["alice"])
        bob = _auth(seeded["sessions"]["bob"])
        assert client.post("/pats", json={"name": "agent"}, headers=alice).status_code == 201
        assert client.post("/pats", json={"name": "agent"}, headers=alice).status_code == 400
        # names are scoped per user: bob may reuse "agent"
        assert client.post("/pats", json={"name": "agent"}, headers=bob).status_code == 201
        assert client.post("/pats", json={"name": "  "}, headers=alice).status_code == 400
        assert (
            client.post("/pats", json={"name": "x", "expires_in_days": 0}, headers=alice).status_code
            == 400
        )
        assert (
            client.post(
                "/pats", json={"name": "x", "expires_in_days": 400}, headers=alice
            ).status_code
            == 400
        )
        assert client.post("/pats", json={"name": "x"}).status_code == 401
        # a principal without agent.use may not mint a gateway token
        assert (
            client.post(
                "/pats", json={"name": "x"}, headers=_auth(seeded["sessions"]["auditor"])
            ).status_code
            == 403
        )
    with database.connect() as conn:
        actions = [row[0] for row in conn.execute("SELECT action FROM audit_events ORDER BY rowid")]
    assert actions.count("pat.create") == 2


def test_revoking_a_token_is_audited_with_its_target(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    with TestClient(create_app(config)) as client:
        alice = _auth(seeded["sessions"]["alice"])
        created = client.post("/pats", json={"name": "agent"}, headers=alice).json()
        assert (
            client.post(f"/pats/{created['id']}/revoke", headers=alice).status_code == 200
        )
    with database.connect() as conn:
        row = conn.execute(
            "SELECT action, target FROM audit_events WHERE action = 'pat.revoke'"
        ).fetchone()
    assert row == ("pat.revoke", created["id"])


def test_personal_credential_wins_and_disabling_it_falls_back_to_the_org_pool(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    cipher = CredentialCipher(config.credential_encryption_key)
    seen: list[str] = []

    def transport(url: str, payload: dict, headers: dict) -> dict:
        seen.append(headers["Authorization"])
        return _response()

    with database.connect() as conn, conn:
        personal_id = add_user_credential(
            conn,
            cipher,
            user_id=seeded["alice"],
            org_id=seeded["org_id"],
            provider="deepseek",
            label="mine",
            secret="sk-alice-personal-9999",
        )

    with TestClient(create_app(config, gateway_transport=transport)) as client:
        alice = _auth(seeded["sessions"]["alice"])
        bob = _auth(seeded["sessions"]["bob"])
        assert client.post("/v1/chat/completions", json=CHAT_BODY, headers=alice).status_code == 200
        assert client.post("/v1/chat/completions", json=CHAT_BODY, headers=bob).status_code == 200
        assert seen == ["Bearer sk-alice-personal-9999", "Bearer sk-org-0000"]

        assert (
            client.post(
                f"/me/credentials/{personal_id}/status", json={"status": "disabled"}, headers=alice
            ).status_code
            == 200
        )
        assert client.post("/v1/chat/completions", json=CHAT_BODY, headers=alice).status_code == 200
        assert seen[-1] == "Bearer sk-org-0000"

    with database.connect() as conn:
        credential_ids = [
            row[0] for row in conn.execute("SELECT credential_id FROM usage_records ORDER BY rowid")
        ]
        assert credential_ids[0] == personal_id
        assert credential_ids[1] != personal_id
        assert credential_ids[2] != personal_id


def test_me_credentials_api_is_self_service_and_scoped_to_the_caller(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    with TestClient(create_app(config)) as client:
        alice = _auth(seeded["sessions"]["alice"])
        bob = _auth(seeded["sessions"]["bob"])
        created = client.post(
            "/me/credentials",
            json={"provider": "deepseek", "label": "mine", "secret": "sk-alice-9999"},
            headers=alice,
        )
        assert created.status_code == 201
        cred_id = created.json()["credential_id"]

        listed = client.get("/me/credentials", headers=alice).json()["credentials"]
        assert [
            (item["label"], item["provider"], item["key_hint"], item["status"]) for item in listed
        ] == [("mine", "deepseek", "9999", "active")]
        assert "secret" not in listed[0] and "secret_ciphertext" not in listed[0]

        assert client.get("/me/credentials", headers=bob).json()["credentials"] == []
        assert (
            client.post(
                "/me/credentials",
                json={"provider": "deepseek", "label": "mine", "secret": "sk-other-0000"},
                headers=alice,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/me/credentials",
                json={"provider": "deepseek", "label": "", "secret": "sk-x"},
                headers=alice,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/me/credentials",
                json={"provider": "deepseek", "label": "x", "secret": ""},
                headers=alice,
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/me/credentials/{cred_id}/status", json={"status": "disabled"}, headers=bob
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/me/credentials/{cred_id}/status", json={"status": "paused"}, headers=alice
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/me/credentials/{cred_id}/status", json={"status": "disabled"}, headers=alice
            ).status_code
            == 200
        )
        listed_after = client.get("/me/credentials", headers=alice).json()["credentials"]
        assert listed_after[0]["status"] == "disabled"
        assert client.get("/me/credentials").status_code == 401
    with database.connect() as conn:
        actions = [row[0] for row in conn.execute("SELECT action FROM audit_events ORDER BY rowid")]
        assert "user_credential.create" in actions
        assert "user_credential.status" in actions
        # ciphertext is stored encrypted, not the plaintext secret
        stored = conn.execute("SELECT secret_ciphertext, key_hint FROM user_credentials").fetchone()
        assert stored[0] != "sk-alice-9999" and stored[1] == "9999"


def test_verify_pat_returns_a_session_shaped_identity_row(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    with database.connect() as conn, conn:
        issued = create_token(
            conn, user_id=seeded["alice"], org_id=seeded["org_id"], name="agent"
        )
        row = verify_pat(conn, issued.token)
        assert row is not None
        assert (row[0], row[1], row[3], row[5]) == (
            issued.token_id,
            seeded["alice"],
            "pat",
            seeded["org_id"],
        )
        assert verify_pat(conn, "not-a-pat") is None
        assert verify_pat(conn, "") is None
