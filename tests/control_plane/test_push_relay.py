"""Push relay payload minimization and fail-open delivery (R11.5)."""

from __future__ import annotations

from pathlib import Path

import pytest

from control_plane.database import Database
from control_plane.devices import create_pairing_code, fetch_tasks, pair_device
from control_plane.push_relay import build_push_payload, deliver_task_cards
from control_plane.rbac import create_organization, create_user


@pytest.fixture
def database(tmp_path: Path) -> Database:
    store = Database(tmp_path / "cp.db")
    store.initialize()
    return store


def test_push_payload_is_whitelist_only() -> None:
    payload = build_push_payload(
        {
            "id": "dt-1",
            "kind": "approval.result",
            "ref_id": "appr-1",
            "summary": "审批approved",
            "created_at": "2026-12-15T00:00:00+00:00",
            "secret": "sk-should-not-leak",
            "command": "rm -rf /",
        }
    )
    assert "secret" not in payload and "command" not in payload
    assert payload["kind"] == "approval.result"


def test_delivery_queues_then_pushes_and_is_fail_open(database: Database, caplog) -> None:
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        user_id = create_user(conn, org_id, "alice")
        pairing = create_pairing_code(conn, user_id)
        _device_id, token = pair_device(conn, code=pairing.code, name="iPhone", platform="ios")

        sent = []
        count = deliver_task_cards(
            conn, user_id=user_id, kind="audit.event", ref_id="audit-1", summary="配额超限",
            sender=lambda device, payload: sent.append((device, payload)),
        )
        assert count == 1 and len(sent) == 1
        assert fetch_tasks(conn, token)[0]["kind"] == "audit.event"

        def broken(device, payload):
            raise OSError("push channel down")

        count = deliver_task_cards(
            conn, user_id=user_id, kind="approval.result", ref_id="appr-2", summary="审批approved",
            sender=broken,
        )
        assert count == 1  # 入库不受推送故障影响
        assert any("push relay failed" in record.message for record in caplog.records)
        assert len(fetch_tasks(conn, token)) == 1
