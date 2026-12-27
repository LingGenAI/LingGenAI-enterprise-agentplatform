"""V1.2 C5: service-token scope split (gateway read-only / management console) + NDJSON audit export."""

from __future__ import annotations

import hashlib
import json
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
GENESIS = "0" * 64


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
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme", org_id=ORG_ID)
        admin = create_user(conn, org_id, "admin1")
        auditor = create_user(conn, org_id, "auditor")
        assign_role(conn, admin, "builtin:org_admin")
        assign_role(conn, auditor, "builtin:auditor")
        create_model(
            conn,
            org_id=org_id,
            name="qwen-plus",
            provider="dashscope",
            upstream_url=UPSTREAM_CHAT,
            visible_roles=("user",),
        )
        other = create_organization(conn, "Beta", org_id=ORG_B)
        admin_b = create_user(conn, other, "admin2")
        assign_role(conn, admin_b, "builtin:org_admin")
        sessions = {
            "admin": issue_session(conn, admin, idp="local", ttl_seconds=3600).token,
            "auditor": issue_session(conn, auditor, idp="local", ttl_seconds=3600).token,
            "admin_b": issue_session(conn, admin_b, idp="local", ttl_seconds=3600).token,
        }
    return {"org_id": org_id, "sessions": sessions}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _account_with_token(
    client: TestClient, admin_session: str, name: str, roles: list[str], scopes: list[str]
) -> tuple[str, str]:
    created = client.post(
        "/service-accounts", json={"name": name, "roles": roles}, headers=_auth(admin_session)
    )
    assert created.status_code == 201, created.text
    account_id = created.json()["service_account_id"]
    issued = client.post(
        f"/service-accounts/{account_id}/tokens",
        json={"name": f"{name}-token", "scopes": scopes},
        headers=_auth(admin_session),
    )
    assert issued.status_code == 201, issued.text
    return account_id, issued.json()["token"]


def _rehash(event: dict) -> str:
    fields = {
        "id": event["id"],
        "ts": event["ts"],
        "actor_id": event["actor_id"],
        "org_id": event["org_id"],
        "action": event["action"],
        "target": event["target"],
        "detail": event["detail"],
    }
    blob = json.dumps(fields, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob + bytes.fromhex(event["prev_hash"])).hexdigest()


def test_gateway_read_scope(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    admin = seeded["sessions"]["admin"]

    with TestClient(create_app(config)) as client:
        # --- issuance validation ---------------------------------------------
        account = client.post(
            "/service-accounts", json={"name": "ro-bot", "roles": ["user"]}, headers=_auth(admin)
        ).json()["service_account_id"]
        for bad in (["bogus"], [], ["agent.use", "bogus"]):
            response = client.post(
                f"/service-accounts/{account}/tokens",
                json={"name": f"t{len(bad)}-{bad}", "scopes": bad},
                headers=_auth(admin),
            )
            assert response.status_code == 400, (bad, response.text)
        multi = client.post(
            f"/service-accounts/{account}/tokens",
            json={"name": "multi", "scopes": ["agent.read", "agent.use"]},
            headers=_auth(admin),
        )
        assert multi.status_code == 201
        assert multi.json()["scopes"] == ["agent.use", "agent.read"]
        default = client.post(
            f"/service-accounts/{account}/tokens", json={"name": "dflt"}, headers=_auth(admin)
        )
        assert default.json()["scopes"] == ["agent.use"]

        # --- read-only surface ------------------------------------------------
        _, read_token = _account_with_token(client, admin, "reader", ["user"], ["agent.read"])
        headers = _auth(read_token)
        assert client.get("/v1/models", headers=headers).status_code == 200
        assert client.get("/context/sources", headers=headers).status_code == 200
        assert client.get("/me/preset", headers=headers).status_code == 200
        assert client.get("/me/skills", headers=headers).status_code == 200
        assert client.get("/me/bootstrap", headers=headers).status_code == 200

        # --- chat stays agent.use ---------------------------------------------
        # scope-mismatched tokens fail closed before model resolution (401),
        # while an agent.use token passes admission and fails later (404 model).
        payload = {"model": "no-such-model", "messages": [{"role": "user", "content": "hi"}]}
        blocked = client.post("/v1/chat/completions", json=payload, headers=headers)
        assert blocked.status_code == 401

        _, full_token = _account_with_token(client, admin, "caller", ["user"], ["agent.use"])
        allowed = client.post(
            "/v1/chat/completions", json=payload, headers=_auth(full_token)
        )
        assert allowed.status_code == 404

        # --- management plane stays closed ------------------------------------
        assert client.get("/service-accounts", headers=headers).status_code == 401
        assert client.get("/audit/search", headers=headers).status_code == 401


def test_console_read_scope_and_audit_export(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    admin = seeded["sessions"]["admin"]

    with TestClient(create_app(config)) as client:
        _, console_token = _account_with_token(
            client, admin, "siem", ["auditor"], ["console.read"]
        )
        headers = _auth(console_token)

        # --- console actor reaches the audit routes ---------------------------
        assert client.get("/audit/search", headers=headers).status_code == 200
        assert client.get("/audit/integrity", headers=headers).status_code == 200

        # --- NDJSON export with chain fields -----------------------------------
        response = client.get("/audit/export", headers=headers)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/x-ndjson")
        events = [json.loads(line) for line in response.text.splitlines() if line]
        assert events
        assert int(response.headers["x-audit-export-count"]) == len(events)
        for event in events:
            assert set(event) == {
                "id", "ts", "actor_id", "org_id", "action", "target", "detail",
                "prev_hash", "hash",
            }
            assert event["hash"] == _rehash(event)
            assert event["org_id"] in (ORG_ID, None) or event["org_id"] == ORG_ID
        # chain order: each row links to the previous one, genesis first
        assert events[0]["prev_hash"] == GENESIS
        for previous, event in zip(events, events[1:]):
            assert event["prev_hash"] == previous["hash"]

        # --- filters and caps --------------------------------------------------
        filtered = client.get(
            "/audit/export", params={"action": "service_account.create"}, headers=headers
        )
        assert filtered.status_code == 200
        filtered_rows = [json.loads(line) for line in filtered.text.splitlines() if line]
        assert filtered_rows and all(
            event["action"] == "service_account.create" for event in filtered_rows
        )
        assert client.get("/audit/export", params={"max_rows": 0}, headers=headers).status_code == 400
        assert (
            client.get("/audit/export", params={"max_rows": 10001}, headers=headers).status_code
            == 400
        )

        # --- the export itself is audited (after the snapshot) ----------------
        trail = client.get(
            "/audit/search", params={"action": "audit.export"}, headers=headers
        ).json()["events"]
        assert trail and any(
            event["detail"]["rows"] == len(events) for event in trail
        )

        # --- scope and RBAC boundaries -----------------------------------------
        _, gateway_token = _account_with_token(
            client, admin, "plain", ["user"], ["agent.use"]
        )
        plain = _auth(gateway_token)
        assert client.get("/audit/search", headers=plain).status_code == 401
        assert client.get("/audit/export", headers=plain).status_code == 401

        _, underprivileged = _account_with_token(
            client, admin, "no-audit", ["user"], ["console.read"]
        )
        assert client.get("/audit/search", headers=_auth(underprivileged)).status_code == 403
        assert client.get("/audit/export", headers=_auth(underprivileged)).status_code == 403

        # non platform-admin cannot export another org
        assert (
            client.get("/audit/export", params={"org_id": ORG_B}, headers=headers).status_code
            == 403
        )

        # sessions keep working unchanged
        assert (
            client.get("/audit/search", headers=_auth(seeded["sessions"]["auditor"])).status_code
            == 200
        )
        assert (
            client.get("/audit/export", headers=_auth(seeded["sessions"]["admin_b"])).status_code
            == 200
        )

    # --- no token material in the audit trail ---------------------------------
    with database.connect() as conn:
        rows = conn.execute(
            "SELECT detail_json FROM audit_events WHERE action = 'service_token.create'"
        ).fetchall()
    assert all("eap_svc_" not in (row[0] or "") for row in rows)
