"""V1.2 C1: embedding models in the catalog + semantic/hybrid builtin KB retrieval."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.credentials import CredentialCipher, add_credential, set_credential_status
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
    """4-dim fake embedding: axis 0 = equipment/inspection, axis 1 = packaging."""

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
        server.requests.append(
            {
                "path": self.path,
                "headers": {key.lower(): value for key, value in self.headers.items()},
                "body": payload,
            }
        )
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
        self.requests: list[dict] = []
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
        sessions = {
            "admin": issue_session(conn, admin, idp="local", ttl_seconds=3600).token,
            "alice": issue_session(conn, alice, idp="local", ttl_seconds=3600).token,
        }
        pat = create_token(conn, user_id=alice, org_id=org_id, name="cli").token
    return {
        "admin": admin,
        "alice": alice,
        "plant": plant,
        "credential_id": credential_id,
        "sessions": sessions,
        "pat": pat,
    }


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _no_arguments_rpc(client: TestClient, token: str, tool: str, arguments: dict | None = None) -> dict:
    params: dict = {"name": tool}
    if arguments is not None:
        params["arguments"] = arguments
    response = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params},
        headers=_auth(token),
    )
    return response.json()["result"]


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


def test_model_kind_keeps_embedding_models_off_the_chat_gateway(
    config: ControlPlaneConfig, database: Database, embedding_upstream: _EmbeddingServer
) -> None:
    seeded = _seed(database, config)
    admin = _auth(seeded["sessions"]["admin"])

    with TestClient(create_app(config)) as client:
        bad_kind = client.post(
            "/models",
            json={
                "name": "bad",
                "provider": "localemb",
                "upstream_url": "https://llm.example.com/v1/embeddings",
                "kind": "vision",
            },
            headers=admin,
        )
        assert bad_kind.status_code == 400
        assert "kind must be one of" in bad_kind.json()["detail"]

        chat = client.post(
            "/models",
            json={
                "name": "chat-small",
                "provider": "localemb",
                "upstream_url": "https://llm.example.com/v1/chat/completions",
            },
            headers=admin,
        )
        assert chat.status_code == 200
        embedding_id = _register_embedding_model(client, admin, embedding_upstream)

        models = client.get("/models", headers=admin).json()["models"]
        by_name = {entry["name"]: entry for entry in models}
        assert by_name["chat-small"]["kind"] == "chat"
        assert by_name["emb-small"]["kind"] == "embedding"
        assert by_name["emb-small"]["upstream_model"] == "text-embed-3"
        # the kind can be corrected through the update route
        promoted = client.post(f"/models/{chat.json()['model_id']}", json={"kind": "embedding"}, headers=admin)
        assert promoted.status_code == 200
        by_name = {entry["name"]: entry for entry in client.get("/models", headers=admin).json()["models"]}
        assert by_name["chat-small"]["kind"] == "embedding"
        assert (
            client.post(
                f"/models/{chat.json()['model_id']}", json={"kind": "nope"}, headers=admin
            ).status_code
            == 400
        )

        # the chat gateway serves chat models only — embedding entries stay invisible
        listed = client.get("/v1/models", headers=_auth(seeded["pat"]))
        assert listed.status_code == 200
        assert [entry["id"] for entry in listed.json()["data"]] == []
        completion = client.post(
            "/v1/chat/completions",
            json={"model": "emb-small", "messages": [{"role": "user", "content": "hi"}]},
            headers=_auth(seeded["pat"]),
        )
        assert completion.status_code == 404
        assert embedding_id

    with database.connect() as conn:
        rows = conn.execute("SELECT detail_json FROM audit_events WHERE action = 'model.create'").fetchall()
        kinds = sorted(json.loads(row[0])["kind"] for row in rows)
        assert kinds == ["chat", "embedding"]


def test_semantic_ingest_and_hybrid_retrieval(
    config: ControlPlaneConfig, database: Database, embedding_upstream: _EmbeddingServer
) -> None:
    seeded = _seed(database, config)
    admin = _auth(seeded["sessions"]["admin"])
    pat = _auth(seeded["pat"])

    with TestClient(create_app(config)) as client:
        _register_embedding_model(client, admin, embedding_upstream)
        source_id = client.post(
            "/context-sources", json={"name": "工艺知识库", "kind": "builtin"}, headers=admin
        ).json()["source_id"]

        first = client.post(
            f"/context-sources/{source_id}/documents",
            json={"title": "设备点检规程", "text": QUALITY_DOC},
            headers=admin,
        )
        assert first.status_code == 201, first.text
        first_body = first.json()
        assert first_body["semantic_chunks"] == first_body["chunk_count"]
        assert first_body["semantic_dim"] == 3
        assert first_body["semantic_model"] == "emb-small"
        assert first_body["semantic_error"] is None
        second = client.post(
            f"/context-sources/{source_id}/documents",
            json={"title": "包装作业指导书", "text": PACKAGING_DOC},
            headers=admin,
        ).json()
        assert second["semantic_chunks"] == second["chunk_count"] > 0

        # the fake upstream saw the org pool key + the upstream model id
        first_call = embedding_upstream.requests[0]["body"]
        assert first_call["model"] == "text-embed-3"
        assert isinstance(first_call["input"], list) and len(first_call["input"]) == first_body["chunk_count"]
        assert embedding_upstream.requests[0]["headers"]["authorization"] == "Bearer sk-emb-0001"

        documents = client.get(f"/context-sources/{source_id}/documents", headers=admin).json()["documents"]
        assert all(doc["semantic_chunks"] == doc["chunk_count"] for doc in documents)

        # "机器检查" shares no bigram with the doc: lexical 0, the fake embedding drives the hit
        semantic_hit = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "机器检查", "top_k": 3},
            headers=pat,
        )
        assert semantic_hit.status_code == 200
        payload = semantic_hit.json()
        assert payload["raw"]["engine"] == "hybrid-hashing+embedding"
        assert payload["raw"]["semantic_model"] == "emb-small"
        assert payload["raw"]["semantic_error"] is None
        top = payload["hits"][0]
        assert top["source"] == "设备点检规程"
        assert top["semantic_score"] >= 0.9
        assert abs(top["score"] - (0.65 * max(top["semantic_score"], 0) + 0.35 * max(top["lexical_score"], 0))) <= 0.001
        other = next(hit for hit in payload["hits"] if hit["source"] == "包装作业指导书")
        assert other["semantic_score"] < 0.1

        packaging = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "封箱 喷码", "top_k": 3},
            headers=pat,
        ).json()
        assert packaging["hits"][0]["source"] == "包装作业指导书"
        assert packaging["hits"][0]["lexical_score"] > 0
        assert packaging["hits"][0]["semantic_score"] > 0.5

        # the platform MCP tool returns the same hybrid payload
        mcp_result = _no_arguments_rpc(
            client, seeded["pat"], "retrieve_context", {"source_id": source_id, "query": "机器检查"}
        )
        assert mcp_result["isError"] is False
        assert mcp_result["structuredContent"]["raw"]["engine"] == "hybrid-hashing+embedding"
        assert mcp_result["structuredContent"]["hits"][0]["source"] == "设备点检规程"

        # query embedding failure degrades to lexical-only on the same source
        embedding_upstream.fail = True
        degraded = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "主轴温度", "top_k": 3},
            headers=pat,
        )
        assert degraded.status_code == 200
        degraded_body = degraded.json()
        assert degraded_body["raw"]["engine"] == "builtin-hashing-vector"
        assert degraded_body["raw"]["semantic_model"] == "emb-small"
        assert "HTTP 500" in degraded_body["raw"]["semantic_error"]
        assert degraded_body["hits"][0]["source"] == "设备点检规程"
        assert degraded_body["hits"][0]["semantic_score"] is None
        assert degraded_body["hits"][0]["lexical_score"] > 0
        embedding_upstream.fail = False

    with database.connect() as conn:
        details = [
            json.loads(row[0])
            for row in conn.execute(
                "SELECT detail_json FROM audit_events WHERE action = 'context_source.document.create'"
            ).fetchall()
        ]
        assert all(detail["semantic_chunks"] > 0 and detail["semantic_error"] is False for detail in details)


def test_embedding_degradation_reindex_and_permissions(
    config: ControlPlaneConfig, database: Database, embedding_upstream: _EmbeddingServer
) -> None:
    seeded = _seed(database, config)
    admin = _auth(seeded["sessions"]["admin"])
    alice_session = _auth(seeded["sessions"]["alice"])
    pat = _auth(seeded["pat"])

    with TestClient(create_app(config)) as client:
        source_id = client.post(
            "/context-sources", json={"name": "工艺知识库", "kind": "builtin"}, headers=admin
        ).json()["source_id"]
        # ingest before an embedding model exists → lexical-only chunks
        plain = client.post(
            f"/context-sources/{source_id}/documents",
            json={"title": "设备点检规程", "text": QUALITY_DOC},
            headers=admin,
        ).json()
        assert plain["semantic_chunks"] == 0 and plain["semantic_model"] is None
        before = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "机器检查", "top_k": 3},
            headers=pat,
        ).json()
        assert before["raw"]["engine"] == "builtin-hashing-vector"
        assert before["raw"]["semantic_model"] is None
        assert before["hits"] == []

        embedding_id = _register_embedding_model(client, admin, embedding_upstream)
        assert alice_session  # alice can retrieve but cannot manage documents
        assert (
            client.post(f"/context-sources/{source_id}/reindex", headers=alice_session).status_code
            == 403
        )
        # a B8 manage grant on the source is enough to run a reindex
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
        reindexed = client.post(f"/context-sources/{source_id}/reindex", headers=alice_session)
        assert reindexed.status_code == 200, reindexed.text
        assert reindexed.json() == {
            "source_id": source_id,
            "chunks": plain["chunk_count"],
            "semantic_chunks": plain["chunk_count"],
            "semantic_dim": 3,
            "semantic_model": "emb-small",
        }
        after = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "机器检查", "top_k": 3},
            headers=pat,
        ).json()
        assert after["raw"]["engine"] == "hybrid-hashing+embedding"
        assert after["hits"][0]["source"] == "设备点检规程"
        docs = client.get(f"/context-sources/{source_id}/documents", headers=admin).json()["documents"]
        assert docs[0]["semantic_chunks"] == plain["chunk_count"]

        # an upstream failure during ingest still stores the document (lexical only)
        embedding_upstream.fail = True
        degraded = client.post(
            f"/context-sources/{source_id}/documents",
            json={"title": "包装作业指导书", "text": PACKAGING_DOC},
            headers=admin,
        )
        assert degraded.status_code == 201
        assert degraded.json()["semantic_chunks"] == 0
        assert "HTTP 500" in degraded.json()["semantic_error"]
        # with the upstream still down, the query embedding fails too → lexical only
        lexical_only = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "封箱 喷码", "top_k": 3},
            headers=pat,
        ).json()
        assert lexical_only["raw"]["engine"] == "builtin-hashing-vector"
        assert "HTTP 500" in lexical_only["raw"]["semantic_error"]
        packaging_hit = next(hit for hit in lexical_only["hits"] if hit["source"] == "包装作业指导书")
        assert packaging_hit["semantic_score"] is None
        assert packaging_hit["lexical_score"] > 0
        assert packaging_hit["score"] == packaging_hit["lexical_score"]

        # once the upstream is back the query embeds again: the already-embedded
        # document scores full hybrid, the new chunk keeps only LEXICAL_WEIGHT × lexical
        embedding_upstream.fail = False
        hybrid_again = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "封箱 喷码", "top_k": 3},
            headers=pat,
        ).json()
        assert hybrid_again["raw"]["engine"] == "hybrid-hashing+embedding"
        packaging_hit = next(hit for hit in hybrid_again["hits"] if hit["source"] == "包装作业指导书")
        assert packaging_hit["semantic_score"] is None
        assert abs(packaging_hit["score"] - 0.35 * packaging_hit["lexical_score"]) <= 0.001

        # reindex while the upstream fails → 502 and the stored vectors survive
        embedding_upstream.fail = True
        failed = client.post(f"/context-sources/{source_id}/reindex", headers=admin)
        assert failed.status_code == 502 and "HTTP 500" in failed.json()["detail"]
        embedding_upstream.fail = False
        still = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "机器检查", "top_k": 3},
            headers=pat,
        ).json()
        assert still["hits"][0]["source"] == "设备点检规程"
        assert still["hits"][0]["semantic_score"] >= 0.9

        # reindex is rejected when no active embedding model exists
        assert (
            client.post(
                f"/models/{embedding_id}/status", json={"status": "disabled"}, headers=admin
            ).status_code
            == 200
        )
        assert (
            client.post(f"/context-sources/{source_id}/reindex", headers=admin).status_code == 400
        )
        no_model = client.post(
            f"/context/sources/{source_id}/retrieve",
            json={"query": "主轴温度", "top_k": 3},
            headers=pat,
        ).json()
        assert no_model["raw"]["engine"] == "builtin-hashing-vector"
        assert no_model["raw"]["semantic_model"] is None
        assert (
            client.post(
                f"/models/{embedding_id}/status", json={"status": "active"}, headers=admin
            ).status_code
            == 200
        )

        # an empty credential pool also degrades (never blocks ingest)
        with database.connect() as conn, conn:
            set_credential_status(conn, seeded["credential_id"], "disabled")
        no_key = client.post(
            f"/context-sources/{source_id}/documents",
            json={"title": "首件检验规程", "text": "首件检验：每班开机后先做首件检验。"},
            headers=admin,
        )
        assert no_key.status_code == 201
        assert no_key.json()["semantic_chunks"] == 0
        assert "no active credential" in no_key.json()["semantic_error"]

    with database.connect() as conn:
        actions = [
            row[0]
            for row in conn.execute("SELECT action FROM audit_events ORDER BY rowid").fetchall()
        ]
        assert "context_source.reindex" in actions
        reindex_detail = json.loads(
            conn.execute(
                "SELECT detail_json FROM audit_events WHERE action = 'context_source.reindex'"
            ).fetchone()[0]
        )
        assert reindex_detail["semantic_model"] == "emb-small"
        assert reindex_detail["chunks"] == reindex_detail["semantic_chunks"]
