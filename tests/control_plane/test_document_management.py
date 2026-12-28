"""V1.2 C6: document preview/pagination, batch import and per-document reindex."""

from __future__ import annotations

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.credentials import CredentialCipher, add_credential
from control_plane.knowledge_base import MAX_BATCH_BYTES, MAX_BATCH_FILES, MAX_PREVIEW_CHARS
from control_plane.rbac import assign_role, create_organization, create_team, create_user
from control_plane.sessions import issue_session
from control_plane.tokens import create_token

ORG_ID = "org-acme"

QUALITY_DOC = (
    "设备点检规程：每日点检主轴温度与气压，记录点检表，异常立即报修，由质量工程师复判。" * 6
    + "\n\n首件检验：每班开机后先做首件检验，确认外观与尺寸合格方可批量生产。" * 6
)
PACKAGING_DOC = "包装作业指导书：产品装入防静电袋，贴合格标签，封箱后在箱外喷码，核对装箱单。" * 4


def _vector(text: str) -> list[float]:
    """3-dim fake embedding: axis 0 = equipment/inspection, axis 1 = packaging."""

    axes = (
        ("设备", "点检", "主轴", "温度", "机器", "检查", "首件", "检验", "复判"),
        ("包装", "装箱", "标签", "封箱", "喷码", "防静电"),
    )
    scores = [1.0 if any(word in text for word in words) else 0.0 for words in axes]
    if not any(scores):
        scores[0] = 0.2
    scores.append(0.05)
    norm = sum(value * value for value in scores) ** 0.5
    return [round(value / norm, 6) for value in scores]


class _EmbeddingHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002 - stdlib signature
        return

    def do_POST(self) -> None:  # noqa: N802 - stdlib naming
        server: _EmbeddingServer = self.server  # type: ignore[assignment]
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            self.send_response(400)
            self.end_headers()
            return
        if server.fail:
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error":"boom"}')
            return
        inputs = payload.get("input") or []
        data = [
            {"object": "embedding", "index": index, "embedding": _vector(text)}
            for index, text in enumerate(inputs)
        ]
        body = json.dumps({"object": "list", "model": payload.get("model"), "data": data}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _EmbeddingServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _EmbeddingHandler)
        self.fail = False

    @property
    def embeddings_url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/v1/embeddings"


@pytest.fixture
def embedding_upstream():
    server = _EmbeddingServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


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


def _seed(database: Database, config: ControlPlaneConfig) -> dict:
    cipher = CredentialCipher.from_config(config.credential_encryption_key)
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme", org_id=ORG_ID)
        plant = create_team(conn, org_id, "plant")
        admin = create_user(conn, org_id, "admin1")
        alice = create_user(conn, org_id, "alice", team_id=plant)
        assign_role(conn, admin, "builtin:org_admin")
        assign_role(conn, alice, "builtin:user")
        credential_id = add_credential(
            conn, cipher, org_id=org_id, provider="localemb", label="emb-key", secret="sk-emb-0001"
        )
        other_org = create_organization(conn, "Other", org_id="org-other")
        foreign = create_user(conn, other_org, "carol")
        assign_role(conn, foreign, "builtin:org_admin")
        sessions = {
            "admin": issue_session(conn, admin, idp="local", ttl_seconds=3600).token,
            "alice": issue_session(conn, alice, idp="local", ttl_seconds=3600).token,
            "foreign": issue_session(conn, foreign, idp="local", ttl_seconds=3600).token,
        }
        pat = create_token(conn, user_id=alice, org_id=org_id, name="cli").token
    return {
        "admin": admin,
        "alice": alice,
        "credential_id": credential_id,
        "sessions": sessions,
        "pat": pat,
    }


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _builtin_source(client: TestClient, headers: dict, name: str = "工艺知识库") -> str:
    response = client.post("/context-sources", json={"name": name, "kind": "builtin"}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["source_id"]


def _b64(content: bytes) -> str:
    return base64.b64encode(content).decode("ascii")


def _register_embedding_model(client: TestClient, admin: dict, upstream: _EmbeddingServer) -> str:
    response = client.post(
        "/models",
        json={
            "name": "emb-small",
            "provider": "localemb",
            "upstream_url": upstream.embeddings_url,
            "upstream_model": "text-embed-3",
            "kind": "embedding",
        },
        headers=admin,
    )
    assert response.status_code == 200, response.text
    return response.json()["model_id"]


def test_document_preview_pagination_and_listing(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    admin = _auth(seeded["sessions"]["admin"])
    alice = _auth(seeded["sessions"]["alice"])

    body_text = "".join(f"第{i:02d}段：首件检验确认外观尺寸合格。" for i in range(20))
    total = len(body_text)

    with TestClient(create_app(config)) as client:
        source_id = _builtin_source(client, admin)
        created = client.post(
            f"/context-sources/{source_id}/documents",
            json={"title": "首件检验规程", "text": body_text},
            headers=admin,
        )
        assert created.status_code == 201, created.text
        document_id = created.json()["document_id"]

        first = client.get(
            f"/context-sources/{source_id}/documents/{document_id}/preview?limit=50", headers=admin
        )
        assert first.status_code == 200, first.text
        page = first.json()
        assert page["id"] == document_id and page["title"] == "首件检验规程"
        assert page["total_chars"] == total and page["char_count"] == total
        assert page["offset"] == 0 and page["limit"] == 50
        assert page["text"] == body_text[:50]
        assert page["has_more"] is True and page["next_offset"] == 50

        second = client.get(
            f"/context-sources/{source_id}/documents/{document_id}/preview?offset=50&limit=50",
            headers=admin,
        ).json()
        assert second["text"] == body_text[50:100]
        assert second["next_offset"] == 100

        tail = client.get(
            f"/context-sources/{source_id}/documents/{document_id}/preview"
            f"?offset={total - 10}&limit=50",
            headers=admin,
        ).json()
        assert tail["text"] == body_text[-10:]
        assert tail["has_more"] is False and tail["next_offset"] is None

        beyond = client.get(
            f"/context-sources/{source_id}/documents/{document_id}/preview"
            f"?offset={total + 100}&limit=50",
            headers=admin,
        ).json()
        assert beyond["text"] == "" and beyond["has_more"] is False
        assert beyond["offset"] == total

        default = client.get(
            f"/context-sources/{source_id}/documents/{document_id}/preview", headers=admin
        ).json()
        assert default["limit"] == 2000 and default["text"] == body_text

        # the normalized content is persisted (migration v28)
        with database.connect() as conn:
            stored = conn.execute(
                "SELECT content FROM kb_documents WHERE id = ?", (document_id,)
            ).fetchone()[0]
        assert stored == body_text

        over_limit = client.get(
            f"/context-sources/{source_id}/documents/{document_id}/preview"
            f"?limit={MAX_PREVIEW_CHARS + 1}",
            headers=admin,
        )
        assert over_limit.status_code == 422
        assert (
            client.get(
                f"/context-sources/{source_id}/documents/{document_id}/preview?offset=-1",
                headers=admin,
            ).status_code
            == 422
        )
        assert (
            client.get(
                f"/context-sources/{source_id}/documents/doc_missing/preview", headers=admin
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"/context-sources/{source_id}/documents/{document_id}/preview", headers=alice
            ).status_code
            == 403
        )

        external = client.post(
            "/context-sources",
            json={"name": "外部检索", "kind": "http", "endpoint_url": "https://rag.example.com/search"},
            headers=admin,
        ).json()["source_id"]
        assert (
            client.get(
                f"/context-sources/{external}/documents/{document_id}/preview", headers=admin
            ).status_code
            == 400
        )

        # a pre-v28 document has no stored content: preview reassembles its chunks
        with database.connect() as conn, conn:
            conn.execute("UPDATE kb_documents SET content = '' WHERE id = ?", (document_id,))
        legacy = client.get(
            f"/context-sources/{source_id}/documents/{document_id}/preview", headers=admin
        ).json()
        assert legacy["char_count"] == total
        assert "第00段" in legacy["text"] and "第19段" in legacy["text"]
        assert total - 500 <= legacy["total_chars"] <= total + 500
        assert legacy["has_more"] is False

        for title in ("B 文档", "C 文档"):
            assert (
                client.post(
                    f"/context-sources/{source_id}/documents",
                    json={"title": title, "text": f"{title}的正文内容。"},
                    headers=admin,
                ).status_code
                == 201
            )
        listed = client.get(f"/context-sources/{source_id}/documents", headers=admin).json()
        assert listed["total"] == 3 and listed["offset"] == 0 and listed["limit"] is None
        assert [doc["title"] for doc in listed["documents"]] == ["B 文档", "C 文档", "首件检验规程"]

        page_one = client.get(
            f"/context-sources/{source_id}/documents?offset=1&limit=1", headers=admin
        ).json()
        assert page_one["total"] == 3 and page_one["offset"] == 1 and page_one["limit"] == 1
        assert [doc["title"] for doc in page_one["documents"]] == ["C 文档"]
        assert (
            client.get(f"/context-sources/{source_id}/documents?limit=0", headers=admin).status_code
            == 422
        )


def test_batch_import_partial_success_and_limits(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    admin = _auth(seeded["sessions"]["admin"])
    alice = _auth(seeded["sessions"]["alice"])
    pat = _auth(seeded["pat"])

    with TestClient(create_app(config)) as client:
        source_id = _builtin_source(client, admin)
        response = client.post(
            f"/context-sources/{source_id}/documents/import-batch",
            json={
                "files": [
                    {
                        "filename": "作业指导.txt",
                        "content_base64": _b64("包装作业指导书：产品装入防静电袋。".encode("gb18030")),
                    },
                    {"filename": "scan.pdf", "content_base64": _b64(b"%PDF-1.4")},
                    {
                        "filename": "notes.md",
                        "content_base64": _b64("# 备货\r\n按生产计划备料。\r\n".encode("utf-8")),
                    },
                    {
                        "filename": "second.txt",
                        "content_base64": "!!!bad!!!",
                        "title": "自定义",
                    },
                ]
            },
            headers=admin,
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["source_id"] == source_id
        assert body["total"] == 4 and body["succeeded"] == 2 and body["failed"] == 2
        ok = [item for item in body["results"] if item["ok"]]
        bad = [item for item in body["results"] if not item["ok"]]
        assert [item["title"] for item in ok] == ["作业指导", "notes"]
        assert [item["format"] for item in ok] == ["txt", "markdown"]
        assert all(item["document_id"].startswith("doc_") for item in ok)
        assert all(item["replaced"] is False and item["semantic_chunks"] == 0 for item in ok)
        assert bad[0]["filename"] == "scan.pdf"
        assert "unsupported document format" in bad[0]["error"]
        assert bad[1]["filename"] == "second.txt"
        assert bad[1]["error"] == "content_base64 is not valid base64"

        listed = client.get(f"/context-sources/{source_id}/documents", headers=admin).json()
        assert sorted(doc["title"] for doc in listed["documents"]) == ["notes", "作业指导"]
        retrieved = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "防静电袋", "top_k": 3},
            headers=pat,
        ).json()
        assert retrieved["hits"][0]["source"] == "作业指导"

        # re-importing the same title inside a later batch replaces the earlier document
        again = client.post(
            f"/context-sources/{source_id}/documents/import-batch",
            json={
                "files": [
                    {"filename": "notes.md", "content_base64": _b64("新版 notes 正文。".encode("utf-8"))},
                    {"filename": "extracted.txt", "content_base64": _b64("第二份新文档。".encode("utf-8")), "title": "显式标题"},
                ]
            },
            headers=admin,
        )
        assert again.status_code == 200, again.text
        again_body = again.json()
        assert again_body["succeeded"] == 2 and again_body["failed"] == 0
        assert again_body["results"][0]["replaced"] is True
        assert again_body["results"][1]["title"] == "显式标题"

        empty = client.post(
            f"/context-sources/{source_id}/documents/import-batch", json={"files": []}, headers=admin
        )
        assert empty.status_code == 400 and "at least one entry" in empty.json()["detail"]

        many = [
            {"filename": f"f{index}.txt", "content_base64": _b64(b"x")}
            for index in range(MAX_BATCH_FILES + 1)
        ]
        too_many = client.post(
            f"/context-sources/{source_id}/documents/import-batch",
            json={"files": many},
            headers=admin,
        )
        assert too_many.status_code == 400
        assert f"at most {MAX_BATCH_FILES} files" in too_many.json()["detail"]

        chunk = b"a" * (4 * 1024 * 1024)
        oversized = [
            {"filename": f"big{index}.txt", "content_base64": _b64(chunk)}
            for index in range(MAX_BATCH_BYTES // (4 * 1024 * 1024) + 1)
        ]
        too_big = client.post(
            f"/context-sources/{source_id}/documents/import-batch",
            json={"files": oversized},
            headers=admin,
        )
        assert too_big.status_code == 413
        assert "batch exceeds" in too_big.json()["detail"]

        forbidden = client.post(
            f"/context-sources/{source_id}/documents/import-batch",
            json={"files": [{"filename": "x.txt", "content_base64": _b64(b"hi")}]},
            headers=alice,
        )
        assert forbidden.status_code == 403

        # a B8 manage grant on the source is enough to import
        assert (
            client.post(
                "/resource-grants",
                json={
                    "resource_type": "context_source",
                    "resource_id": source_id,
                    "principal_type": "user",
                    "principal_id": seeded["alice"],
                    "level": "manage",
                },
                headers=admin,
            ).status_code
            == 201
        )
        allowed = client.post(
            f"/context-sources/{source_id}/documents/import-batch",
            json={"files": [{"filename": "hello.txt", "content_base64": _b64(b"hello world")}]},
            headers=alice,
        )
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["succeeded"] == 1

    with database.connect() as conn:
        rows = conn.execute(
            "SELECT detail_json FROM audit_events WHERE action = 'context_source.document.import_batch'"
        ).fetchall()
        assert len(rows) == 3
        detail = json.loads(rows[0][0])
        assert detail == {
            "total": 4,
            "succeeded": 2,
            "failed": 2,
            "filenames": ["作业指导.txt", "scan.pdf", "notes.md", "second.txt"],
        }
        assert json.loads(rows[1][0])["succeeded"] == 2


def test_reindex_one_document_with_embedding(
    config: ControlPlaneConfig, database: Database, embedding_upstream: _EmbeddingServer
) -> None:
    seeded = _seed(database, config)
    admin = _auth(seeded["sessions"]["admin"])
    alice = _auth(seeded["sessions"]["alice"])
    foreign = _auth(seeded["sessions"]["foreign"])
    pat = _auth(seeded["pat"])

    with TestClient(create_app(config)) as client:
        source_id = _builtin_source(client, admin)
        quality = client.post(
            f"/context-sources/{source_id}/documents",
            json={"title": "设备点检规程", "text": QUALITY_DOC},
            headers=admin,
        ).json()
        packaging = client.post(
            f"/context-sources/{source_id}/documents",
            json={"title": "包装作业指导书", "text": PACKAGING_DOC},
            headers=admin,
        ).json()
        assert quality["semantic_chunks"] == 0 and packaging["semantic_chunks"] == 0
        quality_id = quality["document_id"]
        packaging_id = packaging["document_id"]

        model_id = _register_embedding_model(client, admin, embedding_upstream)

        denied = client.post(
            f"/context-sources/{source_id}/documents/{quality_id}/reindex", headers=alice
        )
        assert denied.status_code == 403
        assert (
            client.post(
                "/resource-grants",
                json={
                    "resource_type": "context_source",
                    "resource_id": source_id,
                    "principal_type": "user",
                    "principal_id": seeded["alice"],
                    "level": "manage",
                },
                headers=admin,
            ).status_code
            == 201
        )
        missing = client.post(
            f"/context-sources/{source_id}/documents/doc_missing/reindex", headers=admin
        )
        assert missing.status_code == 404
        cross_org = client.post(
            f"/context-sources/{source_id}/documents/{quality_id}/reindex", headers=foreign
        )
        assert cross_org.status_code == 404

        reindexed = client.post(
            f"/context-sources/{source_id}/documents/{quality_id}/reindex", headers=alice
        )
        assert reindexed.status_code == 200, reindexed.text
        assert reindexed.json() == {
            "source_id": source_id,
            "document_id": quality_id,
            "chunks": quality["chunk_count"],
            "semantic_chunks": quality["chunk_count"],
            "semantic_dim": 3,
            "semantic_model": "emb-small",
        }
        docs = {
            doc["id"]: doc
            for doc in client.get(f"/context-sources/{source_id}/documents", headers=admin).json()[
                "documents"
            ]
        }
        assert docs[quality_id]["semantic_chunks"] == quality["chunk_count"]
        assert docs[packaging_id]["semantic_chunks"] == 0

        hybrid = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "机器检查", "top_k": 3},
            headers=pat,
        ).json()
        assert hybrid["raw"]["engine"] == "hybrid-hashing+embedding"
        assert hybrid["hits"][0]["source"] == "设备点检规程"
        assert hybrid["hits"][0]["semantic_score"] >= 0.9
        # the other document was not touched: no semantic vector, lexical part only
        packaging_query = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "封箱 喷码", "top_k": 3},
            headers=pat,
        ).json()
        packaging_hit = next(
            hit for hit in packaging_query["hits"] if hit["source"] == "包装作业指导书"
        )
        assert packaging_hit["semantic_score"] is None
        assert abs(packaging_hit["score"] - 0.35 * packaging_hit["lexical_score"]) <= 0.001

        # reindexing the second document flips its chunks to hybrid too
        second = client.post(
            f"/context-sources/{source_id}/documents/{packaging_id}/reindex", headers=admin
        )
        assert second.status_code == 200, second.text
        assert second.json()["semantic_chunks"] == packaging["chunk_count"]
        packaging_query = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "封箱 喷码", "top_k": 3},
            headers=pat,
        ).json()
        packaging_hit = next(
            hit for hit in packaging_query["hits"] if hit["source"] == "包装作业指导书"
        )
        assert packaging_hit["semantic_score"] is not None and packaging_hit["semantic_score"] > 0

        # an upstream failure is a 502 and leaves the stored vectors intact
        embedding_upstream.fail = True
        failed = client.post(
            f"/context-sources/{source_id}/documents/{quality_id}/reindex", headers=admin
        )
        assert failed.status_code == 502 and "HTTP 500" in failed.json()["detail"]
        embedding_upstream.fail = False
        still = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "机器检查", "top_k": 3},
            headers=pat,
        ).json()
        assert still["hits"][0]["source"] == "设备点检规程"
        assert still["hits"][0]["semantic_score"] >= 0.9

        # no active embedding model → 400
        assert (
            client.post(
                f"/models/{model_id}/status", json={"status": "disabled"}, headers=admin
            ).status_code
            == 200
        )
        no_model = client.post(
            f"/context-sources/{source_id}/documents/{quality_id}/reindex", headers=admin
        )
        assert no_model.status_code == 400
        assert "no active embedding model" in no_model.json()["detail"]

    with database.connect() as conn:
        rows = conn.execute(
            "SELECT detail_json FROM audit_events WHERE action = 'context_source.document.reindex'"
        ).fetchall()
        details = [json.loads(row[0]) for row in rows]
        assert any(
            detail["document_id"] == quality_id
            and detail["chunks"] == detail["semantic_chunks"] == quality["chunk_count"]
            and detail["semantic_model"] == "emb-small"
            for detail in details
        )
        assert any(detail["document_id"] == packaging_id for detail in details)
