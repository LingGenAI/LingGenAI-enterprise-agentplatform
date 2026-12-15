"""Device pairing, task pull and approval-result notifications (R11.4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.approvals import decide, define_flow, request_approval
from control_plane.devices import create_pairing_code, enqueue_task, fetch_tasks, pair_device
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session


@pytest.fixture
def database(tmp_path: Path) -> Database:
    store = Database(tmp_path / "cp.db")
    store.initialize()
    return store


def _user(conn) -> str:
    org_id = create_organization(conn, "Acme", org_id="org-acme")
    return create_user(conn, org_id, "alice")


def test_pairing_pull_and_revoke_lifecycle(database: Database) -> None:
    with database.connect() as conn, conn:
        user_id = _user(conn)
        pairing = create_pairing_code(conn, user_id)
        assert len(pairing.code) == 6 and pairing.code.isdigit()

        device_id, token = pair_device(conn, code=pairing.code, name="iPhone", platform="ios")
        assert device_id.startswith("dev_") and token

        # 配对码一次性：再次使用即拒绝。
        from control_plane.devices import DeviceError

        with pytest.raises(DeviceError, match="无效"):
            pair_device(conn, code=pairing.code, name="again", platform="android")

        enqueue_task(conn, user_id=user_id, kind="approval.result", ref_id="appr-1", summary="审批approved")
        tasks = fetch_tasks(conn, token)
        assert len(tasks) == 1 and tasks[0]["kind"] == "approval.result"
        assert fetch_tasks(conn, token) == []  # delivered 后不再重复

        conn.execute("UPDATE devices SET status = 'revoked' WHERE id = ?", (device_id,))
        with pytest.raises(DeviceError, match="撤销"):
            fetch_tasks(conn, token)


def test_expired_pairing_code_is_rejected(database: Database) -> None:
    with database.connect() as conn, conn:
        user_id = _user(conn)
        pairing = create_pairing_code(conn, user_id)
        conn.execute(
            "UPDATE device_pairing_codes SET expires_at = ? WHERE user_id = ?",
            ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(), user_id),
        )
        from control_plane.devices import DeviceError

        with pytest.raises(DeviceError, match="过期"):
            pair_device(conn, code=pairing.code, name="iPhone", platform="ios")


def test_approval_decision_notifies_requester_devices(database: Database) -> None:
    with database.connect() as conn, conn:
        user_id = _user(conn)
        admin = create_user(conn, "org-acme", "admin")
        assign_role(conn, admin, "builtin:org_admin")
        pairing = create_pairing_code(conn, user_id)
        _device_id, token = pair_device(conn, code=pairing.code, name="iPhone", platform="ios")

        define_flow(
            conn, org_id="org-acme", name="签发", trigger="credential.issue", approver_role="org_admin"
        )
        request = request_approval(
            conn, org_id="org-acme", trigger="credential.issue", requester_id=user_id, payload={}
        )
        decide(conn, request.id, approver_id=admin, approved=True)

        tasks = fetch_tasks(conn, token)
        assert len(tasks) == 1
        assert tasks[0]["kind"] == "approval.result" and tasks[0]["ref_id"] == request.id


def test_device_http_surface(tmp_path: Path) -> None:
    config = ControlPlaneConfig(database_path=tmp_path / "cp.db")
    database = Database(config.database_path)
    database.initialize()
    with database.connect() as conn, conn:
        user_id = _user(conn)
        token = issue_session(conn, user_id, idp="local", ttl_seconds=3600).token

    with TestClient(create_app(config)) as client:
        pairing = client.post("/devices/pairing", headers={"Authorization": f"Bearer {token}"})
        assert pairing.status_code == 200
        code = pairing.json()["code"]

        paired = client.post(
            "/devices/pair", json={"code": code, "name": "iPhone 17", "platform": "ios"}
        )
        assert paired.status_code == 200
        device_token = paired.json()["device_token"]

        devices = client.get("/devices", headers={"Authorization": f"Bearer {token}"}).json()
        assert devices["devices"][0]["name"] == "iPhone 17"

        pulled = client.post(
            "/devices/tasks/pull", headers={"Authorization": f"Bearer {device_token}"}
        )
        assert pulled.status_code == 200 and pulled.json()["tasks"] == []

        device_id = paired.json()["device_id"]
        revoked = client.post(
            f"/devices/{device_id}/revoke", headers={"Authorization": f"Bearer {token}"}
        )
        assert revoked.json()["status"] == "revoked"
        denied = client.post(
            "/devices/tasks/pull", headers={"Authorization": f"Bearer {device_token}"}
        )
        assert denied.status_code == 401
