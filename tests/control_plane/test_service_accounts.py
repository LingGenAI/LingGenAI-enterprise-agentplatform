"""B7 remainder: service accounts and service tokens — org-owned non-human identities."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.model_catalog import create_model
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session

ORG_ID = "org-acme"
ORG_B = "org-beta"
UPSTREAM_CHAT = "https://llm.example.com/v1/chat/completions"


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


def _seed(database: Database) -> dict:
    """Two orgs; Acme has admin, alice (user), auditor, two models and two sources."""

    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme", org_id=ORG_ID)
        admin = create_user(conn, org_id, "admin1")
        alice = create_user(conn, org_id, "alice")
        auditor = create_user(conn, org_id, "auditor")
        assign_role(conn, admin, "builtin:org_admin")
        assign_role(conn, alice, "builtin:user")
        assign_role(conn, auditor, "builtin:auditor")
        create_model(
            conn,
            org_id=org_id,
            name="qwen-plus",
            provider="dashscope",
            upstream_url=UPSTREAM_CHAT,
            visible_roles=("user",),
        )
        create_model(
            conn,
            org_id=org_id,
            name="admin-model",
            provider="dashscope",
            upstream_url=UPSTREAM_CHAT,
            visible_roles=("org_admin",),
        )
        # Context sources: one visible to role `user`, one only to org_admin
        conn.execute(
            """
            INSERT INTO context_sources (id, org_id, name, kind, endpoint_url, visible_roles)
            VALUES ('src_user', ?, '产品文档', 'http', 'https://kb.example/retrieve', ?),
                   ('src_admin', ?, '管理员手册', 'http', 'https://kb.example/admin', ?)
            """,
            (org_id, "builtin:user", org_id, "builtin:org_admin"),
        )
        other = create_organization(conn, "Beta", org_id=ORG_B)
        admin_b = create_user(conn, other, "admin2")
        assign_role(conn, admin_b, "builtin:org_admin")
        create_model(
            conn,
            org_id=other,
            name="beta-model",
            provider="dashscope",
            upstream_url=UPSTREAM_CHAT,
        )
        sessions = {
            "admin": issue_session(conn, admin, idp="local", ttl_seconds=3600).token,
            "alice": issue_session(conn, alice, idp="local", ttl_seconds=3600).token,
            "auditor": issue_session(conn, auditor, idp="local", ttl_seconds=3600).token,
            "admin_b": issue_session(conn, admin_b, idp="local", ttl_seconds=3600).token,
        }
    return {"org_id": org_id, "sessions": sessions}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_account(client: TestClient, admin: str, name: str, roles: list[str], **extra):
    return client.post(
        "/service-accounts",
        json={"name": name, "roles": roles, **extra},
        headers=_auth(admin),
    )


def _issue_token(client: TestClient, admin: str, account_id: str, name: str = "ci", **extra):
    return client.post(
        f"/service-accounts/{account_id}/tokens",
        json={"name": name, **extra},
        headers=_auth(admin),
    )


def test_service_account_lifecycle_and_gateway_access(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    admin = _auth(seeded["sessions"]["admin"])

    with TestClient(create_app(config)) as client:
        # --- validation ------------------------------------------------------
        assert _create_account(client, seeded["sessions"]["admin"], "", ["user"]).status_code == 400
        assert _create_account(client, seeded["sessions"]["admin"], "ci-bot", ["nope"]).status_code == 400
        assert (
            _create_account(
                client,
                seeded["sessions"]["admin"],
                "ci-bot",
                ["user"],
                description="x" * 201,
            ).status_code
            == 400
        )

        created = _create_account(
            client,
            seeded["sessions"]["admin"],
            "ci-bot",
            ["user"],
            description="CI 集成 / 定时同步",
        )
        assert created.status_code == 201
        account_id = created.json()["service_account_id"]
        assert account_id.startswith("sa_")
        assert created.json()["status"] == "active"
        assert _create_account(client, seeded["sessions"]["admin"], "ci-bot", ["user"]).status_code == 400

        inventory = client.get("/service-accounts", headers=admin).json()["accounts"]
        assert len(inventory) == 1
        entry = inventory[0]
        assert entry["id"] == account_id
        assert entry["name"] == "ci-bot"
        assert entry["description"] == "CI 集成 / 定时同步"
        assert entry["status"] == "active"
        assert entry["roles"] == [{"id": "builtin:user", "name": "user"}]
        assert entry["tokens"] == []
        assert entry["last_used_at"] is None

        # --- token issuance --------------------------------------------------
        bad_ttl = _issue_token(client, seeded["sessions"]["admin"], account_id, "short", expires_in_days=0)
        assert bad_ttl.status_code == 400
        too_long = _issue_token(client, seeded["sessions"]["admin"], account_id, "long", expires_in_days=366)
        assert too_long.status_code == 400
        issued = _issue_token(client, seeded["sessions"]["admin"], account_id, "ci")
        assert issued.status_code == 201
        token = issued.json()["token"]
        assert token.startswith("eap_svc_") and len(token) > 40
        assert issued.json()["token_id"].startswith("stk_")
        assert issued.json()["scopes"] == ["agent.use"]
        assert datetime.fromisoformat(issued.json()["expires_at"]) > datetime.now(UTC)
        assert _issue_token(client, seeded["sessions"]["admin"], account_id, "ci").status_code == 400

        # --- gateway access with the service token ---------------------------
        models = client.get("/v1/models", headers=_auth(token))
        assert models.status_code == 200
        ids = {item["id"] for item in models.json()["data"]}
        assert "qwen-plus" in ids and "admin-model" not in ids and "beta-model" not in ids
        sources = client.get("/context/sources", headers=_auth(token))
        assert sources.status_code == 200
        assert [item["id"] for item in sources.json()["sources"]] == ["src_user"]
        preset = client.get("/me/preset", headers=_auth(token))
        assert preset.status_code == 200
        assert preset.json() == {"preset": None, "resolved_from": None}
        skills = client.get("/me/skills", headers=_auth(token))
        assert skills.status_code == 200
        assert skills.json() == {"skills": []}
        # management routes stay session-only
        assert client.get("/service-accounts", headers=_auth(token)).status_code == 401
        assert client.get("/users", headers=_auth(token)).status_code == 401

        inventory = client.get("/service-accounts", headers=admin).json()["accounts"]
        token_rows = inventory[0]["tokens"]
        assert len(token_rows) == 1
        assert token_rows[0]["name"] == "ci"
        assert token_rows[0]["status"] == "active"
        assert token_rows[0]["scopes"] == ["agent.use"]
        assert token_rows[0]["last_used_at"] is not None
        assert inventory[0]["last_used_at"] is not None

        # --- role changes take effect immediately ----------------------------
        updated = client.post(
            f"/service-accounts/{account_id}",
            json={"roles": ["auditor"], "description": "监控接入"},
            headers=admin,
        )
        assert updated.status_code == 200 and updated.json()["updated"] is True
        assert client.get("/v1/models", headers=_auth(token)).status_code == 403
        assert client.get("/context/sources", headers=_auth(token)).status_code == 403
        entry = client.get("/service-accounts", headers=admin).json()["accounts"][0]
        assert entry["roles"] == [{"id": "builtin:auditor", "name": "auditor"}]
        assert entry["description"] == "监控接入"
        assert (
            client.post(f"/service-accounts/{account_id}", json={"roles": ["user"]}, headers=admin).status_code
            == 200
        )
        assert client.get("/v1/models", headers=_auth(token)).status_code == 200

        # --- revoke ----------------------------------------------------------
        token_id = issued.json()["token_id"]
        revoked = client.post(f"/service-accounts/{account_id}/tokens/{token_id}/revoke", headers=admin)
        assert revoked.status_code == 200
        assert revoked.json() == {"token_id": token_id, "status": "revoked"}
        assert client.get("/v1/models", headers=_auth(token)).status_code == 401
        assert (
            client.post(f"/service-accounts/{account_id}/tokens/{token_id}/revoke", headers=admin).status_code
            == 404
        )
        entry = client.get("/service-accounts", headers=admin).json()["accounts"][0]
        assert entry["tokens"][0]["status"] == "revoked"

        # --- disable / re-enable fail closed ---------------------------------
        second = _issue_token(client, seeded["sessions"]["admin"], account_id, "ci-2")
        assert second.status_code == 201
        token2 = second.json()["token"]
        assert client.get("/v1/models", headers=_auth(token2)).status_code == 200
        disabled = client.post(
            f"/service-accounts/{account_id}/status", json={"status": "disabled"}, headers=admin
        )
        assert disabled.status_code == 200 and disabled.json()["status"] == "disabled"
        assert client.get("/v1/models", headers=_auth(token2)).status_code == 401
        assert _issue_token(client, seeded["sessions"]["admin"], account_id, "while-off").status_code == 400
        # other principals are unaffected
        assert client.get("/v1/models", headers=_auth(seeded["sessions"]["alice"])).status_code == 200
        assert (
            client.post(
                f"/service-accounts/{account_id}/status", json={"status": "paused"}, headers=admin
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/service-accounts/{account_id}/status", json={"status": "active"}, headers=admin
            ).status_code
            == 200
        )
        assert client.get("/v1/models", headers=_auth(token2)).status_code == 200

        # --- expiry ----------------------------------------------------------
        with database.connect() as conn, conn:
            conn.execute(
                "UPDATE service_tokens SET expires_at = ? WHERE id = ?",
                ("2020-01-01T00:00:00+00:00", second.json()["token_id"]),
            )
        assert client.get("/v1/models", headers=_auth(token2)).status_code == 401

        # --- unknown accounts / bad updates ----------------------------------
        missing = "sa_missing"
        assert _issue_token(client, seeded["sessions"]["admin"], missing, "x").status_code == 404
        assert client.post(f"/service-accounts/{missing}", json={"name": "y"}, headers=admin).status_code == 404
        assert (
            client.post(f"/service-accounts/{missing}/status", json={"status": "disabled"}, headers=admin).status_code
            == 404
        )
        assert (
            client.post(
                f"/service-accounts/{account_id}/tokens/stk_missing/revoke", headers=admin
            ).status_code
            == 404
        )
        assert client.post(f"/service-accounts/{account_id}", json={"name": ""}, headers=admin).status_code == 400

    # --- audit trail (no token material) -------------------------------------
    with database.connect() as conn:
        rows = conn.execute(
            "SELECT action, detail_json FROM audit_events WHERE action LIKE 'service_%'"
        ).fetchall()
    actions = {row[0] for row in rows}
    assert {
        "service_account.create",
        "service_account.update",
        "service_account.status",
        "service_token.create",
        "service_token.revoke",
    } <= actions
    details = "\n".join(row[1] or "" for row in rows)
    assert token not in details and token2 not in details and "eap_svc_" not in details
    # only a digest is stored at rest
    with database.connect() as conn:
        stored = conn.execute("SELECT token_hash FROM service_tokens").fetchall()
    digests = {row[0] for row in stored}
    assert all(len(digest) == 64 for digest in digests)
    assert token not in digests and token2 not in digests


def test_service_account_permissions_and_org_isolation(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    admin = _auth(seeded["sessions"]["admin"])

    with TestClient(create_app(config)) as client:
        created = _create_account(client, seeded["sessions"]["admin"], "sync-bot", ["user"])
        assert created.status_code == 201
        account_id = created.json()["service_account_id"]
        issued = _issue_token(client, seeded["sessions"]["admin"], account_id, "sync").json()
        token = issued["token"]

        # users without service_accounts.manage cannot manage service accounts
        for session in (seeded["sessions"]["alice"], seeded["sessions"]["auditor"]):
            assert client.get("/service-accounts", headers=_auth(session)).status_code == 403
            assert _create_account(client, session, "evil", ["user"]).status_code == 403
            assert _issue_token(client, session, account_id, "evil").status_code == 403
        assert client.get("/service-accounts").status_code == 401

        # another org cannot see or touch the account or its tokens
        other_admin = seeded["sessions"]["admin_b"]
        assert client.get("/service-accounts", headers=_auth(other_admin)).json() == {"accounts": []}
        assert _issue_token(client, other_admin, account_id, "x").status_code == 404
        assert (
            client.post(f"/service-accounts/{account_id}", json={"name": "y"}, headers=_auth(other_admin)).status_code
            == 404
        )
        assert (
            client.post(
                f"/service-accounts/{account_id}/status", json={"status": "disabled"}, headers=_auth(other_admin)
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/service-accounts/{account_id}/tokens/{issued['token_id']}/revoke", headers=_auth(other_admin)
            ).status_code
            == 404
        )

        # the service token only ever sees its own organization's resources
        models = client.get("/v1/models", headers=_auth(token))
        assert models.status_code == 200
        assert {item["id"] for item in models.json()["data"]} == {"qwen-plus"}

        # org_admin granted service_accounts.manage holds it (org-scoped, not platform-only)
        assert client.get("/service-accounts", headers=admin).status_code == 200
