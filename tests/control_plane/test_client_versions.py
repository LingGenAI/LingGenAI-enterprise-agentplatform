"""B6 client release governance: release registry, canary/rollback, version dashboard, minimum gate."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, client_versions, create_app
from control_plane.devices import enqueue_task
from control_plane.rbac import (
    assign_role,
    create_organization,
    create_user,
    has_permission,
)
from control_plane.security import token_digest
from control_plane.sessions import issue_session
from control_plane.tokens import create_token

ORG_ID = "org-acme"
DIGEST = "a" * 64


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


def _seed(database: Database, device_ids: tuple[str, ...] = ()) -> dict:
    """Seed org Acme with admin + alice and one device per ``device_ids``."""

    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme", org_id=ORG_ID)
        admin = create_user(conn, org_id, "admin1")
        alice = create_user(conn, org_id, "alice")
        auditor = create_user(conn, org_id, "auditor")
        assign_role(conn, admin, "builtin:org_admin")
        assign_role(conn, alice, "builtin:user")
        assign_role(conn, auditor, "builtin:auditor")
        tokens = {
            "admin": issue_session(conn, admin, idp="local", ttl_seconds=3600).token,
            "alice": issue_session(conn, alice, idp="local", ttl_seconds=3600).token,
            "auditor": issue_session(conn, auditor, idp="local", ttl_seconds=3600).token,
        }
        device_tokens: dict[str, str] = {}
        for index, device_id in enumerate(device_ids):
            token = f"device-token-{index}-{device_id}"
            conn.execute(
                """
                INSERT INTO devices (id, user_id, org_id, name, platform, token_hash, paired_at)
                VALUES (?, ?, ?, ?, 'macos', ?, ?)
                """,
                (
                    device_id,
                    alice,
                    org_id,
                    f"Mac {index}",
                    token_digest(token),
                    datetime.now(UTC).isoformat(),
                ),
            )
            device_tokens[device_id] = token
    return {
        "org_id": org_id,
        "admin": admin,
        "alice": alice,
        "auditor": auditor,
        "tokens": tokens,
        "device_tokens": device_tokens,
    }


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _device_id_for_bucket(predicate) -> str:
    for index in range(2000):
        candidate = f"dev_bucket_{index:04d}"
        if predicate(client_versions.canary_bucket(ORG_ID, candidate)):
            return candidate
    raise AssertionError("no device id matched the bucket predicate")


def _create(client: TestClient, admin_token: str, version: str, **extra):
    payload = {"version": version, "notes": extra.get("notes", ""), **extra}
    return client.post("/client-releases", json=payload, headers=_auth(admin_token))


def test_release_lifecycle_canary_rollback_and_dashboard(
    config: ControlPlaneConfig, database: Database
) -> None:
    canary_device = _device_id_for_bucket(lambda bucket: bucket < 50)
    stable_device = _device_id_for_bucket(lambda bucket: bucket >= 50)
    seeded = _seed(database, (canary_device, stable_device))
    admin = _auth(seeded["tokens"]["admin"])
    canary_token = seeded["device_tokens"][canary_device]
    stable_token = seeded["device_tokens"][stable_device]

    with TestClient(create_app(config)) as client:
        initial = client.get("/client-releases", headers=admin)
        assert initial.status_code == 200
        assert initial.json() == {
            "releases": [],
            "policy": {"min_supported_version": ""},
            "summary": {
                "devices_total": 2,
                "devices_below_min": 0,
                "by_version": [],
                "unknown_version": 2,
            },
        }

        # register three draft releases
        first = _create(
            client,
            seeded["tokens"]["admin"],
            "0.3.0",
            notes="首个治理版本",
            download_url="https://dl.example.com/linggen-0.3.0.dmg",
            sha256=DIGEST,
        )
        assert first.status_code == 201, first.text
        release_030 = first.json()["release"]
        assert release_030["status"] == "draft" and release_030["version"] == "0.3.0"
        release_040 = _create(client, seeded["tokens"]["admin"], "0.4.0").json()["release"]
        release_050 = _create(client, seeded["tokens"]["admin"], "0.5.0").json()["release"]

        # duplicates and malformed releases are refused
        assert _create(client, seeded["tokens"]["admin"], "0.3.0").status_code == 409
        for bad in (
            {"version": "v1.2"},
            {"version": "1.2.3.4.5"},
            {"version": "0.6.0", "sha256": "xyz"},
            {"version": "0.7.0", "notes": "x" * 2001},
        ):
            assert (
                client.post("/client-releases", json=bad, headers=admin).status_code == 400
            )

        # draft releases are not served yet
        heartbeat = client.post("/devices/heartbeat", json={"version": "0.2.0"}, headers=_auth(canary_token))
        assert heartbeat.status_code == 200, heartbeat.text
        body = heartbeat.json()
        assert body["current_version"] == "0.2.0"
        assert body["target_version"] is None and body["channel"] is None
        assert body["update_available"] is False and body["upgrade_required"] is False

        # activate 0.3.0, then 0.4.0: the previous active release is retired
        activated = client.post(
            f"/client-releases/{release_030['id']}/status",
            json={"status": "active"},
            headers=admin,
        )
        assert activated.status_code == 200
        assert activated.json()["release"]["status"] == "active"
        assert activated.json()["demoted"] == []
        switched = client.post(
            f"/client-releases/{release_040['id']}/status",
            json={"status": "active"},
            headers=admin,
        )
        assert switched.json()["demoted"] == ["0.3.0"]

        # rollback = activating the older release again
        rollback = client.post(
            f"/client-releases/{release_030['id']}/status",
            json={"status": "active"},
            headers=admin,
        )
        assert rollback.status_code == 200
        assert rollback.json()["demoted"] == ["0.4.0"]
        listing = {item["version"]: item["status"] for item in client.get("/client-releases", headers=admin).json()["releases"]}
        assert listing == {"0.3.0": "active", "0.4.0": "retired", "0.5.0": "draft"}

        # a served release reaches devices via heartbeat
        heartbeat = client.post(
            "/devices/heartbeat", json={"version": "0.2.0"}, headers=_auth(canary_token)
        ).json()
        assert heartbeat["channel"] == "stable"
        assert heartbeat["target_version"] == "0.3.0"
        assert heartbeat["update_available"] is True
        assert heartbeat["release"] == {
            "version": "0.3.0",
            "notes": "首个治理版本",
            "download_url": "https://dl.example.com/linggen-0.3.0.dmg",
            "sha256": DIGEST,
        }

        # canary: 0.4.0 active again, 0.5.0 canary at 50% — bucket decides the channel
        assert (
            client.post(
                f"/client-releases/{release_040['id']}/status",
                json={"status": "active"},
                headers=admin,
            ).status_code
            == 200
        )
        canary = client.post(
            f"/client-releases/{release_050['id']}/status",
            json={"status": "canary", "canary_percent": 50},
            headers=admin,
        )
        assert canary.status_code == 200, canary.text
        assert canary.json()["release"]["canary_percent"] == 50
        assert canary.json()["demoted"] == []

        canary_view = client.post(
            "/devices/heartbeat", json={"version": "0.3.0"}, headers=_auth(canary_token)
        ).json()
        assert (canary_view["channel"], canary_view["target_version"]) == ("canary", "0.5.0")
        assert canary_view["update_available"] is True
        stable_view = client.post(
            "/devices/heartbeat", json={"version": "0.3.0"}, headers=_auth(stable_token)
        ).json()
        assert (stable_view["channel"], stable_view["target_version"]) == ("stable", "0.4.0")
        assert stable_view["update_available"] is True

        # invalid transitions
        for payload in (
            {"status": "bogus"},
            {"status": "canary"},
            {"status": "canary", "canary_percent": 0},
            {"status": "canary", "canary_percent": 100},
        ):
            assert (
                client.post(
                    f"/client-releases/{release_050['id']}/status", json=payload, headers=admin
                ).status_code
                == 400
            )
        assert (
            client.post(
                "/client-releases/rel_missing/status", json={"status": "active"}, headers=admin
            ).status_code
            == 404
        )

        # editing metadata is reflected in the next heartbeat
        edited = client.post(
            f"/client-releases/{release_040['id']}",
            json={"notes": "稳定版补丁说明", "sha256": "B" * 64},
            headers=admin,
        )
        assert edited.status_code == 200, edited.text
        assert edited.json()["release"]["sha256"] == "b" * 64
        stable_view = client.post(
            "/devices/heartbeat", json={"version": "0.3.0"}, headers=_auth(stable_token)
        ).json()
        assert stable_view["release"]["notes"] == "稳定版补丁说明"
        assert stable_view["release"]["sha256"] == "b" * 64
        assert (
            client.post("/client-releases/rel_missing", json={"notes": "x"}, headers=admin).status_code
            == 404
        )

        # rolling the canary back sends canary devices to the stable release again
        retired = client.post(
            f"/client-releases/{release_050['id']}/status",
            json={"status": "retired"},
            headers=admin,
        )
        assert retired.status_code == 200
        canary_view = client.post(
            "/devices/heartbeat", json={"version": "0.3.0"}, headers=_auth(canary_token)
        ).json()
        assert (canary_view["channel"], canary_view["target_version"]) == ("stable", "0.4.0")

        # a device already on the target sees no update; dashboard groups reported versions
        stable_view = client.post(
            "/devices/heartbeat", json={"version": "0.4.0"}, headers=_auth(stable_token)
        ).json()
        assert stable_view["update_available"] is False
        assert stable_view["target_version"] == "0.4.0"
        canary_view = client.post(
            "/devices/heartbeat", json={"version": "0.3.0"}, headers=_auth(canary_token)
        ).json()
        assert canary_view["update_available"] is True

        dashboard = client.get("/client-releases", headers=admin).json()
        assert dashboard["summary"] == {
            "devices_total": 2,
            "devices_below_min": 0,
            "by_version": [
                {"version": "0.4.0", "count": 1, "below_min": False},
                {"version": "0.3.0", "count": 1, "below_min": False},
            ],
        }

        # version ordering is numeric (0.10.0 sorts above 0.5.0), not lexicographic
        _create(client, seeded["tokens"]["admin"], "0.10.0")
        versions = [item["version"] for item in client.get("/client-releases", headers=admin).json()["releases"]]
        assert versions == ["0.10.0", "0.5.0", "0.4.0", "0.3.0"]

        with database.connect() as conn:
            actions = {
                row[0]
                for row in conn.execute(
                    "SELECT DISTINCT action FROM audit_events WHERE action LIKE 'client_release.%'"
                )
            }
        assert {"client_release.create", "client_release.update", "client_release.status"} <= actions


def test_minimum_version_gate_blocks_task_pull(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, ("dev_gate_1", "dev_gate_2"))
    admin = _auth(seeded["tokens"]["admin"])
    gate_token = seeded["device_tokens"]["dev_gate_1"]
    silent_token = seeded["device_tokens"]["dev_gate_2"]

    with database.connect() as conn, conn:
        enqueue_task(conn, user_id=seeded["alice"], kind="approval.result", ref_id="appr-9", summary="审批已通过")

    with TestClient(create_app(config)) as client:
        # no policy yet: an old version is reported but not gated
        first = client.post("/devices/heartbeat", json={"version": "0.2.0"}, headers=_auth(gate_token)).json()
        assert first["upgrade_required"] is False and first["blocked"] is False
        pulled = client.post("/devices/tasks/pull", headers=_auth(gate_token))
        assert pulled.status_code == 200 and len(pulled.json()["tasks"]) == 1

        # set the minimum supported version
        policy = client.post(
            "/client-version-policy",
            json={"min_supported_version": "0.3.0"},
            headers=admin,
        )
        assert policy.status_code == 200
        assert policy.json() == {"min_supported_version": "0.3.0"}

        # the 0.2.0 device is flagged and its task pull is refused with 403
        flagged = client.post("/devices/heartbeat", json={"version": "0.2.0"}, headers=_auth(gate_token)).json()
        assert flagged["upgrade_required"] is True and flagged["blocked"] is True
        assert flagged["min_supported_version"] == "0.3.0"
        blocked = client.post("/devices/tasks/pull", headers=_auth(gate_token))
        assert blocked.status_code == 403
        assert "0.2.0" in blocked.json()["detail"] and "0.3.0" in blocked.json()["detail"]

        # a device that never reported a version is not gated
        assert client.post("/devices/tasks/pull", headers=_auth(silent_token)).status_code == 200

        # reporting a supported version lifts the gate
        ok = client.post("/devices/heartbeat", json={"version": "0.3.0"}, headers=_auth(gate_token)).json()
        assert ok["upgrade_required"] is False and ok["blocked"] is False
        assert client.post("/devices/tasks/pull", headers=_auth(gate_token)).status_code == 200

        # numeric comparison: 0.10.0 is above 0.9.0 even though it sorts lower as text
        assert (
            client.post(
                "/client-version-policy", json={"min_supported_version": "0.9.0"}, headers=admin
            ).status_code
            == 200
        )
        newer = client.post("/devices/heartbeat", json={"version": "0.10.0"}, headers=_auth(gate_token)).json()
        assert newer["upgrade_required"] is False
        assert client.post("/devices/tasks/pull", headers=_auth(gate_token)).status_code == 200

        # 0.8.9 is below 0.9.0 and blocked again; the dashboard counts it
        older = client.post("/devices/heartbeat", json={"version": "0.8.9"}, headers=_auth(gate_token)).json()
        assert older["upgrade_required"] is True
        with database.connect() as conn, conn:
            enqueue_task(conn, user_id=seeded["alice"], kind="task.reminder", ref_id=None, summary="再次提醒")
        assert client.post("/devices/tasks/pull", headers=_auth(gate_token)).status_code == 403
        dashboard = client.get("/client-releases", headers=admin).json()
        assert dashboard["summary"]["devices_below_min"] == 1
        assert dashboard["summary"]["by_version"] == [
            {"version": "0.8.9", "count": 1, "below_min": True},
        ]
        assert dashboard["summary"]["unknown_version"] == 1  # dev_gate_2 never reported

        # clearing the policy removes the gate
        cleared = client.post(
            "/client-version-policy", json={"min_supported_version": ""}, headers=admin
        )
        assert cleared.status_code == 200 and cleared.json()["min_supported_version"] == ""
        assert client.post("/devices/tasks/pull", headers=_auth(gate_token)).status_code == 200

        # invalid inputs
        assert (
            client.post(
                "/client-version-policy", json={"min_supported_version": "not-a-version"}, headers=admin
            ).status_code
            == 400
        )
        assert (
            client.post("/devices/heartbeat", json={"version": "abc"}, headers=_auth(gate_token)).status_code
            == 400
        )
        assert client.post("/devices/heartbeat", json={"version": "0.3.0"}).status_code == 401


def test_client_version_permissions_and_audit(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    alice = _auth(seeded["tokens"]["alice"])
    auditor = _auth(seeded["tokens"]["auditor"])
    admin = _auth(seeded["tokens"]["admin"])
    with database.connect() as conn, conn:
        admin_pat = create_token(
            conn, user_id=seeded["admin"], org_id=seeded["org_id"], name="cli"
        ).token

    with TestClient(create_app(config)) as client:
        assert client.get("/client-releases").status_code == 401
        assert client.get("/client-releases", headers=alice).status_code == 403
        assert client.get("/client-releases", headers=auditor).status_code == 403
        assert client.post("/client-releases", json={"version": "0.3.0"}, headers=alice).status_code == 403
        assert (
            client.post(
                "/client-releases/rel_x/status", json={"status": "active"}, headers=alice
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/client-version-policy", json={"min_supported_version": "0.3.0"}, headers=alice
            ).status_code
            == 403
        )
        # PAT stays out of the management surface
        assert client.get("/client-releases", headers=_auth(admin_pat)).status_code == 401

        created = _create(client, seeded["tokens"]["admin"], "0.3.0", notes="治理")
        release_id = created.json()["release"]["id"]
        assert (
            client.post(f"/client-releases/{release_id}", json={"notes": "修订"}, headers=admin).status_code
            == 200
        )
        assert (
            client.post(
                f"/client-releases/{release_id}/status", json={"status": "active"}, headers=admin
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/client-version-policy", json={"min_supported_version": "0.3.0"}, headers=admin
            ).status_code
            == 200
        )

        with database.connect() as conn:
            actions = {
                row[0]
                for row in conn.execute(
                    "SELECT DISTINCT action FROM audit_events WHERE action LIKE 'client_release.%'"
                )
            }
            assert has_permission(conn, seeded["admin"], "clients.manage") is True
            assert has_permission(conn, seeded["alice"], "clients.manage") is False
            assert has_permission(conn, seeded["auditor"], "clients.manage") is False
        assert {
            "client_release.create",
            "client_release.update",
            "client_release.status",
            "client_release.policy",
        } <= actions
