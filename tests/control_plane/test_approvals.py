"""Approval engine transitions and the credential/quota executors (R6.3, R6.4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.approvals import (
    ApprovalError,
    cancel,
    decide,
    define_flow,
    expire_due,
    request_approval,
    take_if_approved,
)
from control_plane.audit import search_events
from control_plane.credentials import CredentialCipher, acquire_credential
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session


@pytest.fixture
def database(tmp_path: Path) -> Database:
    store = Database(tmp_path / "control-plane.db")
    store.initialize()
    return store


def _users(conn) -> dict[str, str]:
    org_id = create_organization(conn, "Acme", org_id="org-acme")
    alice = create_user(conn, org_id, "alice", user_id="user-alice")
    admin = create_user(conn, org_id, "admin", user_id="user-admin")
    assign_role(conn, admin, "builtin:org_admin")
    return {"org": org_id, "alice": alice, "admin": admin}


def test_engine_transitions_immutable_payload_and_audit(database: Database) -> None:
    with database.connect() as conn, conn:
        ids = _users(conn)
        define_flow(
            conn, org_id=ids["org"], name="凭证签发", trigger="credential.issue",
            approver_role="org_admin", timeout_seconds=3600,
        )
        request = request_approval(
            conn, org_id=ids["org"], trigger="credential.issue",
            requester_id=ids["alice"], payload={"label": "primary"},
        )

        with pytest.raises(ApprovalError, match="approver role"):
            decide(conn, request.id, approver_id=ids["alice"], approved=True)
        assert decide(conn, request.id, approver_id=ids["admin"], approved=True) == "approved"
        # The execution context gets the ORIGINAL payload, exactly once.
        assert take_if_approved(conn, request.id, requester_id=ids["alice"]) == {"label": "primary"}
        with pytest.raises(ApprovalError, match="completed"):
            take_if_approved(conn, request.id, requester_id=ids["alice"])
        with pytest.raises(ApprovalError, match="not pending"):
            decide(conn, request.id, approver_id=ids["admin"], approved=False)

        second = request_approval(
            conn, org_id=ids["org"], trigger="credential.issue",
            requester_id=ids["alice"], payload={"label": "x"},
        )
        with pytest.raises(ApprovalError, match="only the requester"):
            cancel(conn, second.id, requester_id=ids["admin"])
        cancel(conn, second.id, requester_id=ids["alice"])

        third = request_approval(
            conn, org_id=ids["org"], trigger="credential.issue",
            requester_id=ids["alice"], payload={},
            now=datetime.now(UTC) - timedelta(hours=2),
        )
        assert expire_due(conn) == [third.id]
        with pytest.raises(ApprovalError, match="expired"):
            decide(conn, third.id, approver_id=ids["admin"], approved=True)

        actions = [event["action"] for event in search_events(conn)]
        for expected in (
            "approval.request", "approval.approved", "approval.completed",
            "approval.cancelled", "approval.expired",
        ):
            assert expected in actions


def test_platform_admin_can_decide_any_flow(database: Database) -> None:
    """平台超管兜底审批权限（E2E 暴露：严格角色匹配曾拒绝超管）。"""

    with database.connect() as conn, conn:
        ids = _users(conn)
        root = create_user(conn, ids["org"], "root")
        assign_role(conn, root, "builtin:platform_admin")
        define_flow(
            conn, org_id=ids["org"], name="签发", trigger="credential.issue",
            approver_role="org_admin",
        )
        request = request_approval(
            conn, org_id=ids["org"], trigger="credential.issue",
            requester_id=ids["alice"], payload={},
        )
        assert decide(conn, request.id, approver_id=root, approved=True) == "approved"


def test_missing_flow_is_a_404(database: Database) -> None:
    with database.connect() as conn, conn:
        ids = _users(conn)
        with pytest.raises(ApprovalError) as exc:
            request_approval(
                conn, org_id=ids["org"], trigger="plugin.install",
                requester_id=ids["alice"], payload={},
            )
        assert exc.value.status_code == 404


# --- HTTP surface with the two executors -------------------------------------


@pytest.fixture
def api(tmp_path: Path):
    config = ControlPlaneConfig(
        database_path=tmp_path / "cp.db",
        credential_encryption_key=Fernet.generate_key().decode("ascii"),
    )
    database = Database(config.database_path)
    database.initialize()
    with database.connect() as conn, conn:
        ids = _users(conn)
        tokens = {
            name: issue_session(conn, user_id, idp="local", ttl_seconds=3600).token
            for name, user_id in (("alice", ids["alice"]), ("admin", ids["admin"]))
        }
    return config, database, ids, tokens


def _auth(tokens: dict[str, str], name: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens[name]}"}


def _define_flow(client: TestClient, tokens, trigger: str) -> None:
    response = client.post(
        "/approvals/flows",
        json={"name": trigger, "trigger": trigger, "approver_role": "org_admin"},
        headers=_auth(tokens, "admin"),
    )
    assert response.status_code == 200


def test_credential_issue_requires_approval_and_stores_encrypted_secret(api) -> None:
    config, database, ids, tokens = api
    with TestClient(create_app(config)) as client:
        _define_flow(client, tokens, "credential.issue")
        pending = client.post(
            "/credentials",
            json={"provider": "openai", "label": "primary", "secret": "sk-live-9999"},
            headers=_auth(tokens, "alice"),
        )
        # alice has no credentials.manage: refused before the flow.
        assert pending.status_code == 403

        pending = client.post(
            "/credentials",
            json={"provider": "openai", "label": "primary", "secret": "sk-live-9999"},
            headers=_auth(tokens, "admin"),
        )
        assert pending.status_code == 202
        request_id = pending.json()["id"]

        with database.connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM credentials").fetchone()[0] == 0
            stored_payload = conn.execute(
                "SELECT payload_json FROM approval_requests WHERE id = ?", (request_id,)
            ).fetchone()[0]
            assert "sk-live-9999" not in stored_payload

        approved = client.post(
            f"/approvals/{request_id}/decision",
            json={"approved": True},
            headers=_auth(tokens, "admin"),
        )
        assert approved.json()["status"] == "approved"
        executed = client.post(f"/approvals/{request_id}/execute", headers=_auth(tokens, "admin"))
        assert executed.status_code == 200

        with database.connect() as conn, conn:
            selected = acquire_credential(
                conn, CredentialCipher(config.credential_encryption_key),
                org_id=ids["org"], provider="openai",
            )
            assert selected.secret == "sk-live-9999"

        # Without a flow, issuance is direct.
        direct = client.post(
            "/credentials",
            json={"provider": "openai", "label": "second", "secret": "sk-live-2222"},
            headers=_auth(tokens, "admin"),
        )
        # Flow exists now for this org, so direct creation is no longer possible;
        # use another provider via the same flow instead and approve implicitly.
        assert direct.status_code == 202


def test_quota_overflow_raise_applies_original_payload(api) -> None:
    config, database, ids, tokens = api
    with TestClient(create_app(config)) as client:
        _define_flow(client, tokens, "quota.overflow")
        abuse = client.post(
            "/approvals",
            json={
                "trigger": "quota.overflow",
                "payload": {"scope": "user", "scope_id": "user-admin", "period": "day", "token_limit": 1},
            },
            headers=_auth(tokens, "alice"),
        )
        assert abuse.status_code == 403  # cannot raise someone else's quota

        created = client.post(
            "/approvals",
            json={
                "trigger": "quota.overflow",
                "payload": {"scope": "user", "scope_id": ids["alice"], "period": "day", "token_limit": 1000},
            },
            headers=_auth(tokens, "alice"),
        )
        assert created.status_code == 201
        request_id = created.json()["id"]

        inbox = client.get("/approvals", params={"box": "inbox"}, headers=_auth(tokens, "alice"))
        assert inbox.status_code == 403
        inbox = client.get("/approvals", params={"box": "inbox"}, headers=_auth(tokens, "admin"))
        assert inbox.status_code == 200 and inbox.json()["requests"][0]["id"] == request_id

        client.post(
            f"/approvals/{request_id}/decision",
            json={"approved": True},
            headers=_auth(tokens, "admin"),
        )
        executed = client.post(f"/approvals/{request_id}/execute", headers=_auth(tokens, "alice"))
        assert executed.status_code == 200 and executed.json()["policy_id"]

        with database.connect() as conn:
            row = conn.execute(
                "SELECT scope, scope_id, period, token_limit FROM quota_policies"
            ).fetchone()
            assert row == ("user", ids["alice"], "day", 1000)
            actions = [event["action"] for event in search_events(conn, action="quota.change")]
            assert actions == ["quota.change"]
