"""V1.2 C2: DOCX/Markdown/TXT document import + preset-mounted MCP servers."""

from __future__ import annotations

import base64
import io
import json
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.knowledge_base import MAX_IMPORT_BYTES
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session
from control_plane.tokens import create_token

ORG_ID = "org-acme"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _make_docx(paragraphs: list[str], table: list[list[str]] | None = None) -> bytes:
    body = "".join(
        f"<w:p><w:r><w:t>{escape(paragraph)}</w:t></w:r></w:p>" for paragraph in paragraphs
    )
    if table:
        rows = "".join(
            "<w:tr>"
            + "".join(
                f"<w:tc><w:p><w:r><w:t>{escape(cell)}</w:t></w:r></w:p></w:tc>" for cell in row
            )
            + "</w:tr>"
            for row in table
        )
        body += f"<w:tbl>{rows}</w:tbl>"
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}"><w:body>{body}</w:body></w:document>'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", document)
    return buffer.getvalue()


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
        alice = create_user(conn, org_id, "alice")
        other_admin = create_user(conn, org_id, "bob")
        assign_role(conn, admin, "builtin:org_admin")
        assign_role(conn, alice, "builtin:user")
        assign_role(conn, other_admin, "builtin:org_admin")
        admin_session = issue_session(conn, admin, idp="local", ttl_seconds=3600).token
        alice_session = issue_session(conn, alice, idp="local", ttl_seconds=3600).token
        pat = create_token(conn, user_id=alice, org_id=org_id, name="cli").token
        # a second organization to prove cross-org ids are rejected
        other_org = create_organization(conn, "Other", org_id="org-other")
        foreign_admin = create_user(conn, other_org, "carol")
        assign_role(conn, foreign_admin, "builtin:org_admin")
        foreign_session = issue_session(conn, foreign_admin, idp="local", ttl_seconds=3600).token
    return {
        "admin": admin,
        "alice": alice,
        "admin_session": admin_session,
        "alice_session": alice_session,
        "foreign_session": foreign_session,
        "pat": pat,
    }


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _builtin_source(client: TestClient, admin: dict, name: str = "工艺知识库") -> str:
    response = client.post("/context-sources", json={"name": name, "kind": "builtin"}, headers=admin)
    assert response.status_code == 201, response.text
    return response.json()["source_id"]


def _import(
    client: TestClient,
    token: dict,
    source_id: str,
    filename: str,
    content: bytes,
    title: str = "",
    prefix: str = "",
) -> "object":
    payload = {
        "filename": filename,
        "content_base64": prefix + base64.b64encode(content).decode("ascii"),
    }
    if title:
        payload["title"] = title
    return client.post(
        f"/context-sources/{source_id}/documents/import", json=payload, headers=token
    )


def test_docx_markdown_and_txt_import(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    admin = _auth(seeded["admin_session"])
    pat = _auth(seeded["pat"])

    with TestClient(create_app(config)) as client:
        source_id = _builtin_source(client, admin)

        docx = _import(
            client,
            admin,
            source_id,
            "设备点检规程.docx",
            _make_docx(
                ["设备点检规程：每日点检主轴温度与气压。", "首件检验：每班开机后确认外观与尺寸合格。"],
                table=[["设备", "每日点检"], ["主轴", "温度与气压"]],
            ),
        )
        assert docx.status_code == 200, docx.text
        body = docx.json()
        assert body["format"] == "docx"
        assert body["filename"] == "设备点检规程.docx"
        assert body["title"] == "设备点检规程"
        assert body["chunk_count"] >= 1 and body["char_count"] > 0
        assert body["replaced"] is False
        assert body["semantic_chunks"] == 0 and body["semantic_model"] is None

        # paragraph text and table cells (joined as "cell | cell") are both searchable
        retrieved = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "设备 每日点检", "top_k": 3},
            headers=pat,
        ).json()
        docx_hit = next(hit for hit in retrieved["hits"] if hit["source"] == "设备点检规程")
        assert "设备 | 每日点检" in docx_hit["text"]

        markdown = _import(
            client,
            admin,
            source_id,
            "packaging.md",
            "# 包装作业指导书\r\n\r\n产品装入防静电袋，贴合格标签，封箱后喷码。\r\n".encode("utf-8"),
        )
        assert markdown.status_code == 200, markdown.text
        markdown_body = markdown.json()
        assert markdown_body["format"] == "markdown"
        assert markdown_body["title"] == "packaging"
        assert markdown_body["replaced"] is False
        packaging = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "防静电袋 喷码", "top_k": 3},
            headers=pat,
        ).json()
        assert packaging["hits"][0]["source"] == "packaging"
        assert "\r" not in packaging["hits"][0]["text"]

        txt = _import(
            client,
            admin,
            source_id,
            "异常处理.txt",
            "异常处理流程：停线报修并记录于点检表。".encode("gb18030"),
        )
        assert txt.status_code == 200, txt.text
        assert txt.json()["format"] == "txt" and txt.json()["title"] == "异常处理"
        abnormal = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "停线报修", "top_k": 3},
            headers=pat,
        ).json()
        assert abnormal["hits"][0]["source"] == "异常处理"

        # data-URL prefixes are tolerated, explicit titles win, a path is stripped
        data_url = _import(
            client,
            admin,
            source_id,
            "../notes.txt",
            "备注便签内容。".encode("utf-8"),
            title="自定义标题 more than enough",
            prefix="data:text/plain;base64,",
        )
        assert data_url.status_code == 200, data_url.text
        assert data_url.json()["filename"] == "notes.txt"
        assert data_url.json()["title"].startswith("自定义标题")

        # re-importing the same title (filename stem) replaces the previous document
        replaced = _import(
            client,
            admin,
            source_id,
            "packaging.md",
            "包装作业指导书（第二版）：产品装入防静电袋并抽真空。".encode("utf-8"),
        )
        assert replaced.status_code == 200
        assert replaced.json()["replaced"] is True
        assert replaced.json()["document_id"] == markdown_body["document_id"]
        documents = client.get(f"/context-sources/{source_id}/documents", headers=admin).json()["documents"]
        assert sorted(doc["title"] for doc in documents) == sorted(
            ["设备点检规程", "packaging", "异常处理", "自定义标题 more than enough"]
        )

    with database.connect() as conn:
        rows = conn.execute(
            "SELECT detail_json FROM audit_events WHERE action = 'context_source.document.import'"
        ).fetchall()
        assert len(rows) == 5
        details = [json.loads(row[0]) for row in rows]
        assert {detail["format"] for detail in details} == {"docx", "markdown", "txt"}
        assert all("text" not in detail for detail in details)


def test_import_validation_and_permissions(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    admin = _auth(seeded["admin_session"])
    alice = _auth(seeded["alice_session"])

    with TestClient(create_app(config)) as client:
        source_id = _builtin_source(client, admin)

        unsupported = _import(client, admin, source_id, "scan.pdf", b"%PDF-1.4")
        assert unsupported.status_code == 400
        assert "unsupported document format" in unsupported.json()["detail"]

        bad_b64 = client.post(
            f"/context-sources/{source_id}/documents/import",
            json={"filename": "x.txt", "content_base64": "!!!not-base64!!!"},
            headers=admin,
        )
        assert bad_b64.status_code == 400 and "not valid base64" in bad_b64.json()["detail"]

        bad_zip = _import(client, admin, source_id, "broken.docx", b"definitely not a zip")
        assert bad_zip.status_code == 400 and "invalid docx file" in bad_zip.json()["detail"]

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("[Content_Types].xml", "<Types/>")
        missing = _import(client, admin, source_id, "nodoc.docx", buffer.getvalue())
        assert missing.status_code == 400 and "word/document.xml is missing" in missing.json()["detail"]

        empty = _import(client, admin, source_id, "empty.txt", b"   \n  ")
        assert empty.status_code == 400

        too_large = _import(
            client, admin, source_id, "big.txt", b"a" * (MAX_IMPORT_BYTES + 1)
        )
        assert too_large.status_code == 413
        assert "import limit" in too_large.json()["detail"]

        blank_name = _import(client, admin, source_id, "   ", b"hello")
        assert blank_name.status_code == 400 and "filename must be" in blank_name.json()["detail"]

        external = client.post(
            "/context-sources",
            json={"name": "外部检索", "kind": "http", "endpoint_url": "https://rag.example.com/search"},
            headers=admin,
        ).json()["source_id"]
        not_builtin = _import(client, admin, external, "x.txt", b"hello")
        assert not_builtin.status_code == 400

        forbidden = _import(client, alice, source_id, "x.txt", b"hello")
        assert forbidden.status_code == 403

        # B8 manage grant on the source is enough
        granted = client.post(
            "/resource-grants",
            json={
                "resource_type": "context_source",
                "resource_id": source_id,
                "principal_type": "user",
                "principal_id": seeded["alice"],
                "level": "manage",
            },
            headers=admin,
        )
        assert granted.status_code == 201
        allowed = _import(client, alice, source_id, "hello.txt", b"hello world")
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["format"] == "txt"


def test_preset_mounts_mcp_servers(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    admin = _auth(seeded["admin_session"])
    alice = _auth(seeded["alice_session"])
    foreign = _auth(seeded["foreign_session"])
    pat = _auth(seeded["pat"])

    def call_my_preset(headers: dict) -> dict:
        response = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "get_my_preset"},
            },
            headers=headers,
        )
        return response.json()["result"]

    with TestClient(create_app(config)) as client:
        docs_mcp = client.post(
            "/mcp-servers",
            json={
                "name": "docs-mcp",
                "transport": "http",
                "endpoint": "https://mcp.example.com/docs",
            },
            headers=admin,
        )
        assert docs_mcp.status_code == 201, docs_mcp.text
        docs_id = docs_mcp.json()["server_id"]
        hidden_mcp = client.post(
            "/mcp-servers",
            json={
                "name": "hidden-mcp",
                "transport": "http",
                "endpoint": "https://mcp.example.com/hidden",
                "visible_roles": ["builtin:org_admin"],
            },
            headers=admin,
        ).json()["server_id"]
        foreign_mcp = client.post(
            "/mcp-servers",
            json={
                "name": "foreign-mcp",
                "transport": "http",
                "endpoint": "https://mcp.example.com/foreign",
            },
            headers=foreign,
        ).json()["server_id"]

        unknown = client.post(
            "/presets",
            json={"name": "bad", "mcp_servers": ["mcp_missing"]},
            headers=admin,
        )
        assert unknown.status_code == 400
        assert "mcp server not found" in unknown.json()["detail"]
        cross_org = client.post(
            "/presets",
            json={"name": "bad2", "mcp_servers": [foreign_mcp]},
            headers=admin,
        )
        assert cross_org.status_code == 400

        # the cap applies to distinct ids after dedupe
        extra_ids = [docs_id]
        for index in range(20):
            extra_ids.append(
                client.post(
                    "/mcp-servers",
                    json={
                        "name": f"bulk-{index}",
                        "transport": "http",
                        "endpoint": f"https://mcp.example.com/bulk-{index}",
                    },
                    headers=admin,
                ).json()["server_id"]
            )
        over = client.post(
            "/presets", json={"name": "too-many", "mcp_servers": extra_ids}, headers=admin
        )
        assert over.status_code == 400 and "at most 20 entries" in over.json()["detail"]
        deduped = client.post(
            "/presets", json={"name": "dedupe", "mcp_servers": [docs_id, docs_id]}, headers=admin
        )
        assert deduped.status_code == 201
        deduped_detail = next(
            preset
            for preset in client.get("/presets", headers=admin).json()["presets"]
            if preset["id"] == deduped.json()["preset_id"]
        )
        assert deduped_detail["mcp_servers"] == [docs_id]

        preset_id = client.post(
            "/presets",
            json={
                "name": "产线助手",
                "model": "",
                "mcp_servers": [docs_id, hidden_mcp],
            },
            headers=admin,
        ).json()["preset_id"]
        listed = client.get("/presets", headers=admin).json()["presets"]
        assert next(p for p in listed if p["id"] == preset_id)["mcp_servers"] == [docs_id, hidden_mcp]
        assert (
            client.post(
                f"/presets/{preset_id}/assignments",
                json={"target_type": "user", "target_id": seeded["alice"]},
                headers=admin,
            ).status_code
            == 200
        )

        me = client.get("/me/preset", headers=alice)
        assert me.status_code == 200, me.text
        payload = me.json()
        assert payload["preset"]["mcp_servers"] == [docs_id, hidden_mcp]
        resolved = payload["resolved_mcp_servers"]
        assert [entry["name"] for entry in resolved] == ["docs-mcp"]
        assert resolved[0]["id"] == docs_id
        assert resolved[0]["transport"] == "http"
        assert resolved[0]["endpoint"] == "https://mcp.example.com/docs"
        assert resolved[0]["proxy_mode"] == "off"

        # B8 access grant unlocks the role-restricted server for alice
        assert (
            client.post(
                "/resource-grants",
                json={
                    "resource_type": "mcp_server",
                    "resource_id": hidden_mcp,
                    "principal_type": "user",
                    "principal_id": seeded["alice"],
                    "level": "access",
                },
                headers=admin,
            ).status_code
            == 201
        )
        me = client.get("/me/preset", headers=alice).json()
        assert [entry["name"] for entry in me["resolved_mcp_servers"]] == ["docs-mcp", "hidden-mcp"]

        # a disabled server drops out of the resolved list
        assert (
            client.post(
                f"/mcp-servers/{hidden_mcp}/status", json={"status": "disabled"}, headers=admin
            ).status_code
            == 200
        )
        me = client.get("/me/preset", headers=alice).json()
        assert [entry["name"] for entry in me["resolved_mcp_servers"]] == ["docs-mcp"]

        # the platform MCP get_my_preset returns the same fields
        mcp_result = call_my_preset(pat)
        assert mcp_result["isError"] is False
        structured = mcp_result["structuredContent"]
        assert structured["preset"]["mcp_servers"] == [docs_id, hidden_mcp]
        assert [entry["name"] for entry in structured["resolved_mcp_servers"]] == ["docs-mcp"]

        # updating the preset replaces the mounted list
        updated = client.post(
            f"/presets/{preset_id}", json={"mcp_servers": [hidden_mcp]}, headers=admin
        )
        assert updated.status_code == 200
        def preset_mcp() -> list[str]:
            return next(
                preset["mcp_servers"]
                for preset in client.get("/presets", headers=admin).json()["presets"]
                if preset["id"] == preset_id
            )

        assert preset_mcp() == [hidden_mcp]
        cleared = client.post(f"/presets/{preset_id}", json={"mcp_servers": []}, headers=admin)
        assert cleared.status_code == 200
        assert preset_mcp() == []
        assert pat  # PAT only used for the MCP call above
