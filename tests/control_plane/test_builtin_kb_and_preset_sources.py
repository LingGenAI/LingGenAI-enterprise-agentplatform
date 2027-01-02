"""B9 remainder: builtin vector knowledge base (local hashing embeddings) and
preset-mounted context sources (resolved on the gateway surface)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.knowledge_base import EMBEDDING_DIM, chunk_text, embed_text
from control_plane.rbac import assign_role, create_organization, create_team, create_user
from control_plane.sessions import issue_session
from control_plane.tokens import create_token

ORG_ID = "org-acme"

FIRST_ARTICLE = (
    "首件检验规程：每班开机后先做首件检验，确认尺寸与外观合格方可批量生产，并录入检验记录。" * 5
    + "\n\n设备点检：每日点检主轴温度、气压与夹具磨损，记录在点检表中，异常立即报修。" * 5
    + "\n\n异常处理：发现批量不良立即停线，隔离在制品并通知质量工程师复判。" * 5
)

PACKAGING = "包装作业指导书：产品装入防静电袋，贴合格标签，封箱后在箱外喷码，核对装箱单。" * 3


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
        plant = create_team(conn, org_id, "plant")
        admin = create_user(conn, org_id, "admin1")
        alice = create_user(conn, org_id, "alice", team_id=plant)
        bob = create_user(conn, org_id, "bob")
        assign_role(conn, admin, "builtin:org_admin")
        assign_role(conn, alice, "builtin:user")
        assign_role(conn, bob, "builtin:user")
        create_organization(conn, "Other", org_id="org-other")
        conn.execute(
            """
            INSERT INTO context_sources (id, org_id, name, kind, endpoint_url)
            VALUES ('src_other_org', 'org-other', '别家知识库', 'http', 'https://kb.example/other')
            """
        )
        sessions = {
            "admin": issue_session(conn, admin, idp="local", ttl_seconds=3600).token,
            "alice": issue_session(conn, alice, idp="local", ttl_seconds=3600).token,
        }
        pats = {
            "alice": create_token(conn, user_id=alice, org_id=org_id, name="cli").token,
            "bob": create_token(conn, user_id=bob, org_id=org_id, name="cli").token,
        }
    return {
        "plant": plant,
        "admin": admin,
        "alice": alice,
        "bob": bob,
        "sessions": sessions,
        "pats": pats,
    }


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _rpc(client: TestClient, token: str, message: dict):
    return client.post("/mcp", json=message, headers=_auth(token))


def _tool_call(client: TestClient, token: str, name: str, arguments: dict | None = None):
    params: dict = {"name": name}
    if arguments is not None:
        params["arguments"] = arguments
    return _rpc(
        client, token, {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": params}
    )


def test_embedding_and_chunking_are_deterministic() -> None:
    """Pure contract: same text → same unit vector; related text scores higher."""

    first = embed_text("首件检验规程与设备点检")
    assert first == embed_text("首件检验规程与设备点检")
    assert len(first) == EMBEDDING_DIM
    assert abs(sum(value * value for value in first) - 1.0) < 1e-6
    assert any(first)
    assert embed_text("   ") == [0.0] * EMBEDDING_DIM

    def cosine(left: list[float], right: list[float]) -> float:
        return sum(a * b for a, b in zip(left, right))

    query = embed_text("首件检验")
    assert cosine(query, embed_text("首件检验：每班开机后先做首件检验")) > 0.3
    assert cosine(query, embed_text("包装作业指导书：装箱与喷码")) < 0.1

    chunks = chunk_text("甲" * 300 + "。" + "乙" * 500)
    assert len(chunks) >= 2
    assert all(chunk for chunk in chunks)
    assert chunk_text("   ") == []
    # windows overlap so continuation context is preserved
    assert chunks[1].startswith(chunks[0][-60:])


def test_builtin_knowledge_base_documents_and_retrieval(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    admin = _auth(seeded["sessions"]["admin"])
    alice_pat = seeded["pats"]["alice"]

    with TestClient(create_app(config)) as client:
        # --- register a builtin source (no endpoint required, URL ignored) -------
        missing_url = client.post(
            "/context-sources", json={"name": "无地址的 HTTP 源", "kind": "http"}, headers=admin
        )
        assert missing_url.status_code == 400
        created = client.post(
            "/context-sources",
            json={"name": "工艺知识库", "kind": "builtin", "endpoint_url": "https://ignored.example"},
            headers=admin,
        )
        assert created.status_code == 201
        source_id = created.json()["source_id"]
        inventory = client.get("/context-sources", headers=admin).json()["sources"]
        builtin = next(item for item in inventory if item["id"] == source_id)
        assert builtin["kind"] == "builtin"
        assert builtin["endpoint_url"] == ""
        assert builtin["document_count"] == 0

        # --- upload documents (chunked + embedded) --------------------------------
        first = client.post(
            f"/context-sources/{source_id}/documents",
            json={"title": "首件检验规程", "text": FIRST_ARTICLE},
            headers=admin,
        )
        assert first.status_code == 201
        assert first.json()["document_id"].startswith("doc_")
        assert first.json()["chunk_count"] >= 2
        assert first.json()["replaced"] is False
        first_doc = first.json()["document_id"]
        second = client.post(
            f"/context-sources/{source_id}/documents",
            json={"title": "包装作业指导书", "text": PACKAGING},
            headers=admin,
        )
        assert second.status_code == 201 and second.json()["replaced"] is False
        listed = client.get(f"/context-sources/{source_id}/documents", headers=admin)
        assert listed.status_code == 200
        assert [doc["title"] for doc in listed.json()["documents"]] == ["包装作业指导书", "首件检验规程"]
        # re-uploading the same title replaces the document in place
        replaced = client.post(
            f"/context-sources/{source_id}/documents",
            json={"title": "首件检验规程", "text": FIRST_ARTICLE + "\n\n新增：首件检验更新标记。"},
            headers=admin,
        )
        assert replaced.status_code == 201
        assert replaced.json()["replaced"] is True
        assert replaced.json()["document_id"] == first_doc
        documents = client.get(f"/context-sources/{source_id}/documents", headers=admin).json()["documents"]
        assert len(documents) == 2
        assert next(doc for doc in documents if doc["id"] == first_doc)["chunk_count"] == replaced.json()["chunk_count"]
        inventory = client.get("/context-sources", headers=admin).json()["sources"]
        assert next(item for item in inventory if item["id"] == source_id)["document_count"] == 2

        # --- validation errors ----------------------------------------------------
        assert (
            client.post(
                f"/context-sources/{source_id}/documents",
                json={"title": " ", "text": "正文"},
                headers=admin,
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/context-sources/{source_id}/documents",
                json={"title": "空正文", "text": "   "},
                headers=admin,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/context-sources/src_missing/documents",
                json={"title": "x", "text": "y"},
                headers=admin,
            ).status_code
            == 404
        )
        legacy = client.post(
            "/context-sources",
            json={"name": "外部检索源", "kind": "http", "endpoint_url": "https://kb.example/retrieve"},
            headers=admin,
        ).json()["source_id"]
        assert (
            client.post(
                f"/context-sources/{legacy}/documents",
                json={"title": "x", "text": "y"},
                headers=admin,
            ).status_code
            == 400
        )
        # alice (builtin:user, no context.manage) cannot manage documents
        assert (
            client.get(
                f"/context-sources/{source_id}/documents",
                headers=_auth(seeded["sessions"]["alice"]),
            ).status_code
            == 403
        )
        # ... but a B8 manage grant on the source is enough
        grant = client.post(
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
        assert grant.status_code == 201
        assert (
            client.get(
                f"/context-sources/{source_id}/documents",
                headers=_auth(seeded["sessions"]["alice"]),
            ).status_code
            == 200
        )
        client.post(
            "/resource-grants/revoke",
            json={
                "resource_type": "context_source",
                "resource_id": source_id,
                "principal_type": "user",
                "principal_id": seeded["alice"],
            },
            headers=admin,
        )

        # --- gateway retrieval: local vector search over chunks --------------------
        sources = client.get("/context/sources", headers=_auth(alice_pat)).json()["sources"]
        assert any(item["id"] == source_id and item["kind"] == "builtin" for item in sources)
        hit = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "首件检验 尺寸 外观", "top_k": 3},
            headers=_auth(alice_pat),
        )
        assert hit.status_code == 200
        payload = hit.json()
        assert payload["kind"] == "builtin"
        assert payload["count"] == len(payload["hits"]) >= 1
        assert payload["hits"][0]["source"] == "首件检验规程"
        assert "首件检验" in payload["hits"][0]["text"]
        assert payload["hits"][0]["score"] > 0
        assert payload["raw"]["engine"] == "builtin-hashing-vector"
        assert payload["raw"]["dim"] == EMBEDDING_DIM
        packaging = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "防静电袋 标签 封箱 喷码", "top_k": 3},
            headers=_auth(alice_pat),
        ).json()
        assert packaging["hits"][0]["source"] == "包装作业指导书"
        limited = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "首件检验", "top_k": 1},
            headers=_auth(alice_pat),
        ).json()
        assert len(limited["hits"]) == 1
        assert (
            client.post(
                f"/context/sources/{source_id}/retrieve",
                json={"query": "  ", "top_k": 3},
                headers=_auth(alice_pat),
            ).status_code
            == 400
        )
        # the platform MCP tool retrieves from the builtin source too
        mcp_result = _tool_call(
            client, alice_pat, "retrieve_context", {"source_id": source_id, "query": "首件检验 停线"}
        ).json()["result"]
        assert mcp_result["isError"] is False
        assert mcp_result["structuredContent"]["raw"]["engine"] == "builtin-hashing-vector"
        assert mcp_result["structuredContent"]["hits"]

        # --- visibility + B8 grant still gate the builtin source -------------------
        assert (
            client.post(
                f"/context-sources/{source_id}",
                json={"visible_roles": ["org_admin"]},
                headers=admin,
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/context/sources/{source_id}/retrieve",
                json={"query": "首件检验"},
                headers=_auth(alice_pat),
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/resource-grants",
                json={
                    "resource_type": "context_source",
                    "resource_id": source_id,
                    "principal_type": "user",
                    "principal_id": seeded["alice"],
                    "level": "access",
                },
                headers=admin,
            ).status_code
            == 201
        )
        assert (
            client.post(
                f"/context/sources/{source_id}/retrieve",
                json={"query": "首件检验"},
                headers=_auth(alice_pat),
            ).status_code
            == 200
        )

        # --- disable blocks retrieval; delete removes hits --------------------------
        assert (
            client.post(
                f"/context-sources/{source_id}/status", json={"status": "disabled"}, headers=admin
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/context/sources/{source_id}/retrieve",
                json={"query": "首件检验"},
                headers=_auth(alice_pat),
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/context-sources/{source_id}/status", json={"status": "active"}, headers=admin
            ).status_code
            == 200
        )
        deleted = client.post(
            f"/context-sources/{source_id}/documents/{second.json()['document_id']}/delete",
            headers=admin,
        )
        assert deleted.status_code == 200 and deleted.json()["deleted"] is True
        assert (
            client.post(
                f"/context-sources/{source_id}/documents/{second.json()['document_id']}/delete",
                headers=admin,
            ).status_code
            == 404
        )
        remaining = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "防静电袋 标签 封箱 喷码", "top_k": 5},
            headers=_auth(alice_pat),
        ).json()
        assert all(item["source"] != "包装作业指导书" for item in remaining["hits"])

    # --- audit ------------------------------------------------------------------
    with database.connect() as conn:
        doc_create_rows = conn.execute(
            "SELECT detail_json FROM audit_events WHERE action = 'context_source.document.create' ORDER BY rowid"
        ).fetchall()
        assert len(doc_create_rows) == 3  # two uploads + one replace
        assert any(json.loads(row[0])["replaced"] is True for row in doc_create_rows)
        doc_delete_rows = conn.execute(
            "SELECT detail_json FROM audit_events WHERE action = 'context_source.document.delete'"
        ).fetchall()
        assert [json.loads(row[0])["document_id"] for row in doc_delete_rows] == [
            second.json()["document_id"]
        ]
        retrieve_rows = conn.execute(
            "SELECT detail_json FROM audit_events WHERE action = 'context.retrieve' ORDER BY rowid"
        ).fetchall()
        assert retrieve_rows
        details = [json.loads(row[0]) for row in retrieve_rows]
        assert all("query" not in detail and "query_chars" in detail for detail in details)
        assert any(detail.get("via") == "mcp_endpoint" for detail in details)
        # document ids embeds nothing secret; source row has no secret
        secret_row = conn.execute(
            "SELECT secret_ciphertext FROM context_sources WHERE id = ?", (source_id,)
        ).fetchone()
        assert secret_row[0] is None


def test_preset_context_sources_resolve_for_the_effective_preset(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database)
    admin = _auth(seeded["sessions"]["admin"])
    alice_session = seeded["sessions"]["alice"]
    alice_pat = seeded["pats"]["alice"]

    with TestClient(create_app(config)) as client:
        builtin = client.post(
            "/context-sources", json={"name": "工艺知识库", "kind": "builtin"}, headers=admin
        ).json()["source_id"]
        restricted = client.post(
            "/context-sources",
            json={
                "name": "受限知识库",
                "kind": "http",
                "endpoint_url": "https://kb.example/restricted",
                "visible_roles": ["org_admin"],
            },
            headers=admin,
        ).json()["source_id"]
        disabled = client.post(
            "/context-sources",
            json={"name": "停用知识库", "kind": "http", "endpoint_url": "https://kb.example/off"},
            headers=admin,
        ).json()["source_id"]
        assert (
            client.post(
                f"/context-sources/{disabled}/status", json={"status": "disabled"}, headers=admin
            ).status_code
            == 200
        )

        # --- validation: unknown / cross-org ids and the 20-entry cap --------------
        assert (
            client.post(
                "/presets",
                json={"name": "坏预设", "context_sources": ["src_missing"]},
                headers=admin,
            ).status_code
            == 400
        )
        cross = client.post(
            "/presets",
            json={"name": "跨组织", "context_sources": ["src_other_org"]},
            headers=admin,
        )
        assert cross.status_code == 400
        assert "context source not found in this organization" in cross.json()["detail"]
        too_many = client.post(
            "/presets",
            json={"name": "太多", "context_sources": [f"src_{index}" for index in range(21)]},
            headers=admin,
        )
        assert too_many.status_code == 400
        assert "at most 20" in too_many.json()["detail"]

        # --- create + list carry the mounted source ids ----------------------------
        created = client.post(
            "/presets",
            json={
                "name": "产线助手",
                "system_prompt": "你是产线助手",
                "context_sources": [builtin, restricted, disabled, builtin],
            },
            headers=admin,
        )
        assert created.status_code == 201
        preset_id = created.json()["preset_id"]
        listed = client.get("/presets", headers=admin).json()["presets"]
        preset = next(item for item in listed if item["id"] == preset_id)
        assert preset["context_sources"] == [builtin, restricted, disabled]
        assert (
            client.post(
                f"/presets/{preset_id}/assignments",
                json={"target_type": "team", "target_id": seeded["plant"]},
                headers=admin,
            ).status_code
            == 200
        )

        # --- /me/preset resolves only active, caller-visible mounted sources -------
        mine = client.get("/me/preset", headers=_auth(alice_pat))
        assert mine.status_code == 200
        body = mine.json()
        assert body["preset"]["id"] == preset_id
        assert body["preset"]["context_sources"] == [builtin, restricted, disabled]
        assert body["resolved_context_sources"] == [
            {"id": builtin, "name": "工艺知识库", "kind": "builtin"}
        ]
        assert body["resolved_from"] == {
            "target_type": "team",
            "target_id": seeded["plant"],
            "target_label": "plant",
        }
        # a B8 access grant surfaces the restricted source in the resolved list
        assert (
            client.post(
                "/resource-grants",
                json={
                    "resource_type": "context_source",
                    "resource_id": restricted,
                    "principal_type": "user",
                    "principal_id": seeded["alice"],
                    "level": "access",
                },
                headers=admin,
            ).status_code
            == 201
        )
        granted = client.get("/me/preset", headers=_auth(alice_pat)).json()
        assert [item["id"] for item in granted["resolved_context_sources"]] == [builtin, restricted]
        # bob has no assignment anywhere
        nobody = client.get("/me/preset", headers=_auth(seeded["pats"]["bob"])).json()
        assert nobody == {"preset": None, "resolved_from": None}

        # --- update shortens the mounted list; validation still applies ------------
        assert (
            client.post(
                f"/presets/{preset_id}",
                json={"context_sources": ["src_missing"]},
                headers=admin,
            ).status_code
            == 400
        )
        updated = client.post(
            f"/presets/{preset_id}", json={"context_sources": [builtin]}, headers=admin
        )
        assert updated.status_code == 200
        after = client.get("/me/preset", headers=_auth(alice_pat)).json()
        assert after["preset"]["context_sources"] == [builtin]
        assert [item["id"] for item in after["resolved_context_sources"]] == [builtin]
        # the manager-facing list reflects the change on the same data path
        assert (
            client.post(
                f"/presets/{preset_id}",
                json={"context_sources": [builtin, disabled]},
                headers=admin,
            ).status_code
            == 200
        )
        assert [item["id"] for item in client.get("/me/preset", headers=_auth(alice_pat)).json()["resolved_context_sources"]] == [builtin]

        # --- the platform MCP tool returns the same resolution ---------------------
        mcp_preset = _tool_call(client, alice_pat, "get_my_preset", {}).json()["result"]
        assert mcp_preset["isError"] is False
        payload = mcp_preset["structuredContent"]
        assert payload["preset"]["context_sources"] == [builtin, disabled]
        assert payload["resolved_context_sources"] == [
            {"id": builtin, "name": "工艺知识库", "kind": "builtin"}
        ]
        assert payload["resolved_from"]["target_type"] == "team"

        # --- a delegated preset manager (B8 manage grant) may edit the mount list --
        assert (
            client.post(
                "/resource-grants",
                json={
                    "resource_type": "preset",
                    "resource_id": preset_id,
                    "principal_type": "user",
                    "principal_id": seeded["alice"],
                    "level": "manage",
                },
                headers=admin,
            ).status_code
            == 201
        )
        assert (
            client.post(
                f"/presets/{preset_id}",
                json={"context_sources": [builtin, restricted]},
                headers=_auth(alice_session),
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/presets/{preset_id}",
                json={"context_sources": ["src_missing"]},
                headers=_auth(alice_session),
            ).status_code
            == 400
        )
