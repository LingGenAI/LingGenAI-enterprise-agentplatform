"""Skill package library (V1.1 B3): ZIP validation, versioning, bindings, effective sync."""

from __future__ import annotations

import hashlib
import io
import os
import zipfile
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.rbac import (
    assign_role,
    create_organization,
    create_team,
    create_user,
    has_permission,
)
from control_plane.sessions import issue_session
from control_plane.tokens import create_token


def skill_md(name: str = "mes-sop", version: str = "1.0.0", description: str = "MES SOP 查询与报工指引。") -> str:
    return f"---\nname: {name}\ndescription: {description}\nversion: {version}\n---\n\n# {name} Skill\n\n正文。\n"


def make_zip(entries: dict[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path, content in entries.items():
            archive.writestr(path, content)
    return buffer.getvalue()


def standard_zip(name: str = "mes-sop", version: str = "1.0.0", *, root_dir: bool = True) -> bytes:
    prefix = f"{name}/" if root_dir else ""
    return make_zip(
        {
            f"{prefix}SKILL.md": skill_md(name, version),
            f"{prefix}scripts/run.py": "print('ok')\n",
        }
    )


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
        sessions = {
            username: issue_session(conn, user_id, idp="local", ttl_seconds=3600).token
            for username, user_id in (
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
        "sessions": sessions,
        "pat": pat,
    }


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _upload(client: TestClient, admin_token: str, data: bytes, **params):
    return client.post(
        "/skills",
        params=params or None,
        content=data,
        headers={**_auth(admin_token), "Content-Type": "application/zip"},
    )


def test_upload_validation_and_versioning(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    admin = _auth(seeded["sessions"]["admin"])
    with TestClient(create_app(config)) as client:
        empty = client.get("/skills", headers=admin).json()
        assert empty == {"skills": [], "pending": []}

        # directory-wrapped archive; macOS junk entries are ignored
        archive = make_zip(
            {
                "mes-sop/SKILL.md": skill_md("mes-sop", "1.0.0"),
                "mes-sop/scripts/run.py": "print('ok')\n",
                "mes-sop/scripts/__pycache__/run.cpython-313.pyc": b"\x00\x01",
                "__MACOSX/mes-sop/._SKILL.md": b"junk",
                "mes-sop/.DS_Store": b"junk",
            }
        )
        uploaded = _upload(client, seeded["sessions"]["admin"], archive)
        assert uploaded.status_code == 201, uploaded.text
        body = uploaded.json()
        skill_id = body["skill_id"]
        assert skill_id.startswith("skill_")
        assert body["name"] == "mes-sop"
        assert body["version"] == "1.0.0"
        assert body["created"] is True
        assert body["file_count"] == 3
        assert len(body["sha256"]) == 64
        first_version_id = body["version_id"]

        listing = client.get("/skills", headers=admin).json()
        assert listing["pending"] == []
        entry = listing["skills"][0]
        assert entry["name"] == "mes-sop"
        assert entry["status"] == "active"
        assert entry["description"] == "MES SOP 查询与报工指引。"
        assert entry["current_version"]["version"] == "1.0.0"
        assert entry["current_version"]["is_current"] is True
        assert len(entry["versions"]) == 1
        assert entry["bindings"] == {"presets": [], "users": []}

        # a second version (root-level SKILL.md form) becomes current
        second = _upload(client, seeded["sessions"]["admin"], standard_zip("mes-sop", "2.0.0", root_dir=False))
        assert second.status_code == 201, second.text
        second_body = second.json()
        assert second_body["created"] is False
        assert second_body["skill_id"] == skill_id
        assert second_body["version"] == "2.0.0"
        assert second_body["version_id"] != first_version_id

        # the same version cannot be uploaded twice
        duplicate = _upload(client, seeded["sessions"]["admin"], standard_zip("mes-sop", "2.0.0"))
        assert duplicate.status_code == 400

        entry = client.get("/skills", headers=admin).json()["skills"][0]
        assert entry["current_version"]["version"] == "2.0.0"
        assert [v["version"] for v in entry["versions"]] == ["2.0.0", "1.0.0"]

        # roll the current version back
        switched = client.post(
            f"/skills/{skill_id}/version",
            json={"version_id": first_version_id},
            headers=admin,
        )
        assert switched.status_code == 200
        entry = client.get("/skills", headers=admin).json()["skills"][0]
        assert entry["current_version"]["version"] == "1.0.0"
        assert (
            client.post(
                f"/skills/{skill_id}/version",
                json={"version_id": "skillver_missing"},
                headers=admin,
            ).status_code
            == 404
        )

        # name/version/description query overrides work without frontmatter
        bare = make_zip({"SKILL.md": "# bare\n"})
        overridden = _upload(
            client,
            seeded["sessions"]["admin"],
            bare,
            name="manual-skill",
            version="0.1.0",
            description="手工上传",
        )
        assert overridden.status_code == 201, overridden.text
        assert overridden.json()["name"] == "manual-skill"
        assert overridden.json()["version"] == "0.1.0"

        # --- invalid archives are rejected before storage -------------------
        bad_cases = [
            b"not a zip",
            make_zip({"README.md": "no skill md"}),
            make_zip({"a/SKILL.md": skill_md("a"), "b/SKILL.md": skill_md("b")}),
            make_zip({"pack/SKILL.md": skill_md("pack"), "stray.txt": "x"}),
            make_zip({"pack/SKILL.md": skill_md("pack"), "pack/../escape.txt": "x"}),
            make_zip({"/abs.txt": "x", "SKILL.md": skill_md("pack")}),
            make_zip({"pack\\SKILL.md": skill_md("pack")}),
            make_zip({"SKILL.md": "---\nname: pack\n\ndescription: 未闭合\n"}),
            make_zip({"SKILL.md": skill_md("Bad Name!")}),
            make_zip({"SKILL.md": skill_md("pack", description="x" * 201)}),
            make_zip({"SKILL.md": skill_md("pack"), **{f"f{i}.txt": "x" for i in range(201)}}),
            make_zip({"SKILL.md": skill_md("pack"), "big.txt": "x" * (9 * 1024 * 1024)}),
            make_zip({"SKILL.md": b"\xff\xfe not utf8"}),
        ]
        for case in bad_cases:
            response = _upload(client, seeded["sessions"]["admin"], case)
            assert response.status_code == 400, response.text[:200]

        # symlink inside the archive is refused
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive_file:
            archive_file.writestr("pack/SKILL.md", skill_md("pack"))
            link = zipfile.ZipInfo("pack/link")
            link.external_attr = (0o120777 << 16)
            archive_file.writestr(link, "SKILL.md")
        assert _upload(client, seeded["sessions"]["admin"], buffer.getvalue()).status_code == 400

        # oversized upload is refused with 413
        assert _upload(client, seeded["sessions"]["admin"], os.urandom(2 * 1024 * 1024 + 1)).status_code == 413

        # nothing invalid reached the library
        names = {item["name"] for item in client.get("/skills", headers=admin).json()["skills"]}
        assert names == {"mes-sop", "manual-skill"}


def test_bindings_and_effective_skills_sync(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    admin = _auth(seeded["sessions"]["admin"])
    with TestClient(create_app(config)) as client:
        sop = _upload(client, seeded["sessions"]["admin"], standard_zip("mes-sop", "1.0.0")).json()
        report = _upload(client, seeded["sessions"]["admin"], standard_zip("report-gen", "1.0.0")).json()
        sop_id, report_id = sop["skill_id"], report["skill_id"]

        preset = client.post(
            "/presets",
            json={"name": "产线助手", "skills": ["mes-sop", "ghost-skill"]},
            headers=admin,
        )
        assert preset.status_code == 201
        preset_id = preset.json()["preset_id"]
        assert (
            client.post(
                f"/presets/{preset_id}/assignments",
                json={"target_type": "team", "target_id": seeded["plant"]},
                headers=admin,
            ).status_code
            == 200
        )

        # presets reference mes-sop; ghost-skill is pending upload
        listing = client.get("/skills", headers=admin).json()
        assert listing["pending"] == ["ghost-skill"]
        by_name = {item["name"]: item for item in listing["skills"]}
        assert by_name["mes-sop"]["bindings"]["presets"] == [
            {"id": preset_id, "name": "产线助手"}
        ]

        # team-inherited preset gives alice (child team) and bob (parent team) the skill
        alice_skills = client.get("/me/skills", headers=_auth(seeded["sessions"]["alice"])).json()["skills"]
        assert [s["name"] for s in alice_skills] == ["mes-sop"]
        assert alice_skills[0]["source"] == "preset"
        assert alice_skills[0]["version"] == "1.0.0"
        bob_skills = client.get("/me/skills", headers=_auth(seeded["sessions"]["bob"])).json()["skills"]
        assert [s["name"] for s in bob_skills] == ["mes-sop"]
        assert client.get("/me/skills", headers=_auth(seeded["sessions"]["carol"])).json() == {"skills": []}

        # direct user binding adds a skill for that user only
        bound = client.post(
            f"/skills/{report_id}/bindings",
            json={"target_type": "user", "target_id": seeded["alice"]},
            headers=admin,
        )
        assert bound.status_code == 200
        assert bound.json()["bound"] is True
        alice_skills = client.get("/me/skills", headers=_auth(seeded["sessions"]["alice"])).json()["skills"]
        assert [(s["name"], s["source"]) for s in alice_skills] == [
            ("mes-sop", "preset"),
            ("report-gen", "user"),
        ]
        assert [
            s["name"]
            for s in client.get("/me/skills", headers=_auth(seeded["sessions"]["bob"])).json()["skills"]
        ] == ["mes-sop"]
        by_name = {item["name"]: item for item in client.get("/skills", headers=admin).json()["skills"]}
        assert by_name["report-gen"]["bindings"]["users"] == [
            {"id": seeded["alice"], "username": "alice"}
        ]

        # PAT works on the sync surface too
        pat_skills = client.get("/me/skills", headers=_auth(seeded["pat"])).json()["skills"]
        assert [s["name"] for s in pat_skills] == ["mes-sop", "report-gen"]

        # download returns the exact bytes whose sha256 is advertised
        download = client.get("/me/skills/mes-sop/download", headers=_auth(seeded["sessions"]["alice"]))
        assert download.status_code == 200
        assert download.headers["content-type"].startswith("application/zip")
        assert download.headers["x-skill-version"] == "1.0.0"
        assert download.headers["x-skill-sha256"] == alice_skills[0]["sha256"]
        assert hashlib.sha256(download.content).hexdigest() == alice_skills[0]["sha256"]
        with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
            assert set(archive.namelist()) == {"SKILL.md", "scripts/run.py"}

        # not in the effective set → 404 (bob cannot pull alice's direct skill; carol has none)
        assert client.get("/me/skills/report-gen/download", headers=_auth(seeded["sessions"]["bob"])).status_code == 404
        assert client.get("/me/skills/mes-sop/download", headers=_auth(seeded["sessions"]["carol"])).status_code == 404

        # new version is what the desktop downloads; rollback changes it back
        second = _upload(client, seeded["sessions"]["admin"], standard_zip("mes-sop", "2.0.0")).json()
        download = client.get("/me/skills/mes-sop/download", headers=_auth(seeded["sessions"]["alice"]))
        assert download.headers["x-skill-version"] == "2.0.0"
        assert (
            client.post(
                f"/skills/{sop_id}/version",
                json={"version_id": sop["version_id"]},
                headers=admin,
            ).status_code
            == 200
        )
        download = client.get("/me/skills/mes-sop/download", headers=_auth(seeded["sessions"]["alice"]))
        assert download.headers["x-skill-version"] == "1.0.0"
        assert download.headers["x-skill-sha256"] == alice_skills[0]["sha256"]

        # disabling a package removes it from every effective set and download 404s
        assert client.post(f"/skills/{sop_id}/status", json={"status": "disabled"}, headers=admin).status_code == 200
        assert client.get("/me/skills/mes-sop/download", headers=_auth(seeded["sessions"]["bob"])).status_code == 404
        assert [
            s["name"]
            for s in client.get("/me/skills", headers=_auth(seeded["sessions"]["bob"])).json()["skills"]
        ] == []
        assert client.post(f"/skills/{sop_id}/status", json={"status": "active"}, headers=admin).status_code == 200
        assert [
            s["name"]
            for s in client.get("/me/skills", headers=_auth(seeded["sessions"]["bob"])).json()["skills"]
        ] == ["mes-sop"]

        # binding a skill to a preset appends it to presets.skills, so the team sees it
        assert (
            client.post(
                f"/skills/{report_id}/bindings",
                json={"target_type": "preset", "target_id": preset_id},
                headers=admin,
            ).status_code
            == 200
        )
        preset_view = next(
            p for p in client.get("/presets", headers=admin).json()["presets"] if p["id"] == preset_id
        )
        assert preset_view["skills"] == ["mes-sop", "ghost-skill", "report-gen"]
        assert [
            s["name"]
            for s in client.get("/me/skills", headers=_auth(seeded["sessions"]["bob"])).json()["skills"]
        ] == ["mes-sop", "report-gen"]

        # unbinding from the preset takes it back from the team
        assert (
            client.post(
                f"/skills/{report_id}/bindings/remove",
                json={"target_type": "preset", "target_id": preset_id},
                headers=admin,
            ).status_code
            == 200
        )
        assert [
            s["name"]
            for s in client.get("/me/skills", headers=_auth(seeded["sessions"]["bob"])).json()["skills"]
        ] == ["mes-sop"]
        assert (
            client.post(
                f"/skills/{report_id}/bindings/remove",
                json={"target_type": "user", "target_id": seeded["alice"]},
                headers=admin,
            ).status_code
            == 200
        )
        assert [
            s["name"]
            for s in client.get("/me/skills", headers=_auth(seeded["sessions"]["alice"])).json()["skills"]
        ] == ["mes-sop"]

        # invalid binding targets
        assert (
            client.post(
                f"/skills/{sop_id}/bindings",
                json={"target_type": "user", "target_id": "user_missing"},
                headers=admin,
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/skills/{sop_id}/bindings",
                json={"target_type": "preset", "target_id": "preset_missing"},
                headers=admin,
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/skills/{sop_id}/bindings",
                json={"target_type": "team", "target_id": seeded["plant"]},
                headers=admin,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/skills/skill_missing/bindings",
                json={"target_type": "user", "target_id": seeded["alice"]},
                headers=admin,
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/skills/{sop_id}/bindings/remove",
                json={"target_type": "user", "target_id": seeded["bob"]},
                headers=admin,
            ).status_code
            == 404
        )

        # audit trail covers every mutating skill action
        with database.connect() as conn:
            actions = {
                row[0]
                for row in conn.execute("SELECT DISTINCT action FROM audit_events WHERE action LIKE 'skill.%'")
            }
        assert {"skill.upload", "skill.version", "skill.status", "skill.bind", "skill.unbind"} <= actions


def test_skill_permissions(config: ControlPlaneConfig, database: Database) -> None:
    seeded = _seed(database)
    with TestClient(create_app(config)) as client:
        alice = _auth(seeded["sessions"]["alice"])
        admin = _auth(seeded["sessions"]["admin"])

        assert client.get("/skills").status_code == 401
        assert client.get("/skills", headers=alice).status_code == 403
        assert _upload(client, seeded["sessions"]["alice"], standard_zip()).status_code == 403
        assert client.get("/me/skills").status_code == 401
        assert client.get("/me/skills", headers=_auth(seeded["sessions"]["auditor"])).status_code == 403
        assert client.get("/me/skills", headers=alice).status_code == 200
        assert client.get("/me/skills", headers=_auth(seeded["pat"])).status_code == 200
        # PAT stays out of the management surface
        assert client.get("/skills", headers=_auth(seeded["pat"])).status_code == 401
        assert client.get("/me/skills/mes-sop/download", headers=alice).status_code == 404

        with database.connect() as conn:
            assert has_permission(conn, seeded["admin"], "skills.manage") is True
            assert has_permission(conn, seeded["alice"], "skills.manage") is False
            assert has_permission(conn, seeded["auditor"], "skills.manage") is False
