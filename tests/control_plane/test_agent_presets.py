"""Agent preset templates (V1.1 B2): CRUD, team/user assignment, effective resolution."""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.model_catalog import create_model
from control_plane.quota import upsert_policy
from control_plane.rbac import (
    assign_role,
    create_organization,
    create_team,
    create_user,
    has_permission,
)
from control_plane.sessions import issue_session
from control_plane.tokens import create_token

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
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        admin = create_user(conn, org_id, "admin1")
        plant = create_team(conn, org_id, "plant")
        line_a = create_team(conn, org_id, "line-a", parent_id=plant)
        bob = create_user(conn, org_id, "bob", team_id=plant)
        alice = create_user(conn, org_id, "alice", team_id=line_a)
        carol = create_user(conn, org_id, "carol")
        auditor = create_user(conn, org_id, "auditor")
        assign_role(conn, admin, "builtin:org_admin")
        assign_role(conn, bob, "builtin:user")
        assign_role(conn, alice, "builtin:user")
        assign_role(conn, carol, "builtin:user")
        assign_role(conn, auditor, "builtin:auditor")
        create_model(
            conn,
            org_id=org_id,
            name="deepseek-chat",
            provider="deepseek",
            upstream_url=UPSTREAM_CHAT,
            upstream_model="deepseek-upstream",
        )
        policy_id = upsert_policy(
            conn, scope="org", scope_id=org_id, period="month", token_limit=100000
        )
        sessions = {
            name: issue_session(conn, user_id, idp="local", ttl_seconds=3600).token
            for name, user_id in (
                ("admin", admin),
                ("bob", bob),
                ("alice", alice),
                ("carol", carol),
                ("auditor", auditor),
            )
        }
        pat = create_token(conn, user_id=alice, org_id=org_id, name="agent", expires_in_days=30).token
    return {
        "org_id": org_id,
        "admin": admin,
        "bob": bob,
        "alice": alice,
        "carol": carol,
        "auditor": auditor,
        "plant": plant,
        "line_a": line_a,
        "policy_id": policy_id,
        "sessions": sessions,
        "pat": pat,
    }


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_preset(client: TestClient, admin_token: str, **fields) -> str:
    response = client.post("/presets", json=fields, headers=_auth(admin_token))
    assert response.status_code == 201, response.text
    return response.json()["preset_id"]


def test_team_tree_inheritance_and_user_override_resolve_effective_preset(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    with TestClient(create_app(config)) as client:
        admin = _auth(seeded["sessions"]["admin"])
        line_preset = _create_preset(
            client,
            seeded["sessions"]["admin"],
            name="产线助手",
            description="面向产线员工的默认助理",
            system_prompt="你是产线助手，先查 SOP 再回答。",
            model="deepseek-chat",
            skills=["mes-sop", "mes-sop", " sop "],
            tools=["terminal", "files"],
            quota_policy_id=seeded["policy_id"],
        )
        qa_preset = _create_preset(client, seeded["sessions"]["admin"], name="质检助手")

        assigned = client.post(
            f"/presets/{line_preset}/assignments",
            json={"target_type": "team", "target_id": seeded["plant"]},
            headers=admin,
        )
        assert assigned.status_code == 200
        assert assigned.json()["assigned"] is True

        # direct team member resolves the preset and sees the source target
        bob = client.get("/me/preset", headers=_auth(seeded["sessions"]["bob"])).json()
        assert bob["preset"]["id"] == line_preset
        assert bob["preset"]["name"] == "产线助手"
        assert bob["preset"]["model"] == "deepseek-chat"
        assert bob["preset"]["skills"] == ["mes-sop", "sop"]
        assert bob["preset"]["tools"] == ["terminal", "files"]
        assert bob["preset"]["quota_policy_id"] == seeded["policy_id"]
        assert bob["preset"]["system_prompt"] == "你是产线助手，先查 SOP 再回答。"
        assert bob["resolved_from"] == {
            "target_type": "team",
            "target_id": seeded["plant"],
            "target_label": "plant",
        }

        # member of a child team inherits the parent team's preset
        alice = client.get("/me/preset", headers=_auth(seeded["sessions"]["alice"])).json()
        assert alice["preset"]["id"] == line_preset
        assert alice["resolved_from"]["target_type"] == "team"
        assert alice["resolved_from"]["target_id"] == seeded["plant"]

        # a user without a team resolves nothing
        carol = client.get("/me/preset", headers=_auth(seeded["sessions"]["carol"])).json()
        assert carol == {"preset": None, "resolved_from": None}

        # a direct user assignment beats the team chain
        by_user = client.post(
            f"/presets/{qa_preset}/assignments",
            json={"target_type": "user", "target_id": seeded["alice"]},
            headers=admin,
        )
        assert by_user.status_code == 200
        alice = client.get("/me/preset", headers=_auth(seeded["sessions"]["alice"])).json()
        assert alice["preset"]["id"] == qa_preset
        assert alice["resolved_from"] == {
            "target_type": "user",
            "target_id": seeded["alice"],
            "target_label": "alice",
        }

        # a newly provisioned user in the covered team inherits the team preset immediately
        # (trial install = 5 seats; disable the auditor to free one)
        assert (
            client.post(
                f"/users/{seeded['auditor']}/status",
                json={"status": "disabled"},
                headers=admin,
            ).status_code
            == 200
        )
        created = client.post(
            "/users",
            json={"username": "dave", "team_id": seeded["line_a"]},
            headers=admin,
        )
        assert created.status_code == 201
        dave_id = created.json()["id"]
        with database.connect() as conn, conn:
            assign_role(conn, dave_id, "builtin:user")
            dave_token = issue_session(conn, dave_id, idp="local", ttl_seconds=3600).token
        dave = client.get("/me/preset", headers=_auth(dave_token)).json()
        assert dave["preset"]["id"] == line_preset
        assert dave["resolved_from"]["target_type"] == "team"

        inventory = client.get("/presets", headers=admin).json()["presets"]
        by_id = {item["id"]: item for item in inventory}
        assert by_id[line_preset]["assignments"] == [
            {
                "target_type": "team",
                "target_id": seeded["plant"],
                "target_label": "plant",
                "assigned_at": by_id[line_preset]["assignments"][0]["assigned_at"],
            }
        ]
        assert by_id[qa_preset]["assignments"][0]["target_type"] == "user"
        assert by_id[qa_preset]["assignments"][0]["target_label"] == "alice"


def test_reassignment_unassign_and_target_validation(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    with TestClient(create_app(config)) as client:
        admin = _auth(seeded["sessions"]["admin"])
        first = _create_preset(client, seeded["sessions"]["admin"], name="preset-one")
        second = _create_preset(client, seeded["sessions"]["admin"], name="preset-two")
        bob = _auth(seeded["sessions"]["bob"])

        assert (
            client.post(
                f"/presets/{first}/assignments",
                json={"target_type": "user", "target_id": seeded["bob"]},
                headers=admin,
            ).status_code
            == 200
        )
        assert client.get("/me/preset", headers=bob).json()["preset"]["id"] == first

        # re-assigning to the same target replaces the previous binding
        assert (
            client.post(
                f"/presets/{second}/assignments",
                json={"target_type": "user", "target_id": seeded["bob"]},
                headers=admin,
            ).status_code
            == 200
        )
        assert client.get("/me/preset", headers=bob).json()["preset"]["id"] == second
        inventory = {p["id"]: p for p in client.get("/presets", headers=admin).json()["presets"]}
        assert inventory[first]["assignments"] == []
        assert len(inventory[second]["assignments"]) == 1

        # removing the (now replaced) old binding is a 404; removing the live binding works
        assert (
            client.post(
                f"/presets/{first}/assignments/remove",
                json={"target_type": "user", "target_id": seeded["bob"]},
                headers=admin,
            ).status_code
            == 404
        )
        removed = client.post(
            f"/presets/{second}/assignments/remove",
            json={"target_type": "user", "target_id": seeded["bob"]},
            headers=admin,
        )
        assert removed.status_code == 200
        assert removed.json()["removed"] is True
        assert client.get("/me/preset", headers=bob).json() == {
            "preset": None,
            "resolved_from": None,
        }

        # target validation
        assert (
            client.post(
                f"/presets/{first}/assignments",
                json={"target_type": "user", "target_id": "user_missing"},
                headers=admin,
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/presets/{first}/assignments",
                json={"target_type": "team", "target_id": "team_missing"},
                headers=admin,
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/presets/{first}/assignments",
                json={"target_type": "role", "target_id": "builtin:user"},
                headers=admin,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/presets/preset_missing/assignments",
                json={"target_type": "team", "target_id": seeded["plant"]},
                headers=admin,
            ).status_code
            == 404
        )

        # another organization's user is out of scope
        with database.connect() as conn:
            other_org = create_organization(conn, "Other Org")
            stranger = create_user(conn, other_org, "stranger")
            other_team = create_team(conn, other_org, "other-team")
        assert (
            client.post(
                f"/presets/{first}/assignments",
                json={"target_type": "user", "target_id": stranger},
                headers=admin,
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/presets/{first}/assignments",
                json={"target_type": "team", "target_id": other_team},
                headers=admin,
            ).status_code
            == 400
        )


def test_disabled_presets_fall_through_the_chain(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    with TestClient(create_app(config)) as client:
        admin = _auth(seeded["sessions"]["admin"])
        bob = _auth(seeded["sessions"]["bob"])
        team_preset = _create_preset(client, seeded["sessions"]["admin"], name="team-default")
        user_preset = _create_preset(client, seeded["sessions"]["admin"], name="user-special")
        assert (
            client.post(
                f"/presets/{team_preset}/assignments",
                json={"target_type": "team", "target_id": seeded["plant"]},
                headers=admin,
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/presets/{user_preset}/assignments",
                json={"target_type": "user", "target_id": seeded["bob"]},
                headers=admin,
            ).status_code
            == 200
        )
        assert client.get("/me/preset", headers=bob).json()["preset"]["id"] == user_preset

        # disabling the user preset lets the team preset take over
        assert (
            client.post(
                f"/presets/{user_preset}/status", json={"status": "disabled"}, headers=admin
            ).status_code
            == 200
        )
        assert client.get("/me/preset", headers=bob).json()["preset"]["id"] == team_preset
        assert (
            client.post(f"/presets/{team_preset}/status", json={"status": "disabled"}, headers=admin)
            .status_code
            == 200
        )
        assert client.get("/me/preset", headers=bob).json() == {
            "preset": None,
            "resolved_from": None,
        }
        assert (
            client.post(
                f"/presets/{user_preset}/status", json={"status": "active"}, headers=admin
            ).status_code
            == 200
        )
        assert client.get("/me/preset", headers=bob).json()["preset"]["id"] == user_preset

        assert (
            client.post(
                f"/presets/{user_preset}/status", json={"status": "bogus"}, headers=admin
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/presets/preset_missing/status", json={"status": "disabled"}, headers=admin
            ).status_code
            == 404
        )


def test_preset_validation_and_update(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    with TestClient(create_app(config)) as client:
        admin = _auth(seeded["sessions"]["admin"])

        def post(**fields):
            return client.post("/presets", json={"name": "p", **fields}, headers=admin)

        assert post(model="ghost-model").status_code == 400
        assert post(quota_policy_id="quota_missing").status_code == 400
        assert post(system_prompt="x" * 8001).status_code == 400
        assert post(skills=["x" * 65]).status_code == 400
        assert post(skills=[f"s{i}" for i in range(51)]).status_code == 400
        assert client.post("/presets", json={"name": "  "}, headers=admin).status_code == 400

        created = post(
            name="draft",
            description="d",
            system_prompt="prompt",
            model="deepseek-chat",
            skills=[" a ", "a", "", "b"],
            tools=["terminal"],
            quota_policy_id=seeded["policy_id"],
        )
        assert created.status_code == 201
        preset_id = created.json()["preset_id"]
        assert preset_id.startswith("preset_")
        assert post(name="draft").status_code == 400  # duplicate name in the org

        listed = client.get("/presets", headers=admin).json()["presets"]
        entry = next(p for p in listed if p["id"] == preset_id)
        assert entry["skills"] == ["a", "b"]
        assert entry["tools"] == ["terminal"]
        assert entry["model"] == "deepseek-chat"
        assert entry["quota_policy_id"] == seeded["policy_id"]
        assert entry["status"] == "active"

        updated = client.post(
            f"/presets/{preset_id}",
            json={
                "name": "renamed",
                "description": "新描述",
                "system_prompt": "新提示词",
                "model": "",
                "skills": ["c"],
                "tools": ["files", "web"],
                "quota_policy_id": "",
            },
            headers=admin,
        )
        assert updated.status_code == 200
        entry = next(
            p for p in client.get("/presets", headers=admin).json()["presets"] if p["id"] == preset_id
        )
        assert entry["name"] == "renamed"
        assert entry["description"] == "新描述"
        assert entry["system_prompt"] == "新提示词"
        assert entry["model"] == ""
        assert entry["skills"] == ["c"]
        assert entry["tools"] == ["files", "web"]
        assert entry["quota_policy_id"] == ""

        assert (
            client.post(f"/presets/{preset_id}", json={"model": "ghost"}, headers=admin).status_code
            == 400
        )
        assert (
            client.post("/presets/preset_missing", json={"name": "x"}, headers=admin).status_code
            == 404
        )

        with database.connect() as conn:
            actions = {
                row[0]
                for row in conn.execute(
                    "SELECT DISTINCT action FROM audit_events WHERE action LIKE 'preset.%'"
                )
            }
        assert {"preset.create", "preset.update"} <= actions

        # quota policy scoped to another org is rejected
        with database.connect() as conn:
            other_org = create_organization(conn, "Other Org")
            other_policy = upsert_policy(
                conn, scope="org", scope_id=other_org, period="month", token_limit=10
            )
        assert (
            client.post(
                f"/presets/{preset_id}", json={"quota_policy_id": other_policy}, headers=admin
            ).status_code
            == 400
        )


def test_permissions_and_me_preset_authentication(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    with TestClient(create_app(config)) as client:
        admin = _auth(seeded["sessions"]["admin"])
        alice = _auth(seeded["sessions"]["alice"])
        pat = _auth(seeded["pat"])
        auditor = _auth(seeded["sessions"]["auditor"])

        assert client.get("/presets", headers=alice).status_code == 403
        assert client.post("/presets", json={"name": "x"}, headers=alice).status_code == 403
        assert (
            client.post(
                "/presets/preset_x/assignments",
                json={"target_type": "user", "target_id": seeded["alice"]},
                headers=alice,
            ).status_code
            == 403
        )

        # /me/preset accepts a session or a PAT, needs agent.use
        assert client.get("/me/preset").status_code == 401
        assert client.get("/me/preset", headers=auditor).status_code == 403
        assert client.get("/me/preset", headers=alice).status_code == 200
        assert client.get("/me/preset", headers=pat).status_code == 200
        # PAT stays out of the management surface
        assert client.get("/presets", headers=pat).status_code == 401

        with database.connect() as conn:
            assert has_permission(conn, seeded["admin"], "presets.manage") is True
            assert has_permission(conn, seeded["alice"], "presets.manage") is False
            assert has_permission(conn, seeded["auditor"], "presets.manage") is False
