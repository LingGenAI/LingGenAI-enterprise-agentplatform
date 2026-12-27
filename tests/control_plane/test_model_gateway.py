"""Enterprise model gateway contracts: catalog → quota → pool → forward → meter (V1.1)."""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.credentials import CredentialCipher, add_credential
from control_plane.model_catalog import create_model, set_model_status, set_model_visible_roles
from control_plane.quota import begin_request, upsert_policy
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session

UPSTREAM_CHAT = "https://llm.example.com/v1/chat/completions"
UPSTREAM_LITE = "https://llm.example.com/v1/lite/chat/completions"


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
    cipher = CredentialCipher(config.credential_encryption_key)
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        user_id = create_user(conn, org_id, "alice")
        assign_role(conn, user_id, "builtin:user")
        add_credential(
            conn,
            cipher,
            org_id=org_id,
            provider="deepseek",
            label="key-0",
            secret="sk-pool-0000",
        )
        chat_id = create_model(
            conn,
            org_id=org_id,
            name="deepseek-chat",
            provider="deepseek",
            upstream_url=UPSTREAM_CHAT,
            upstream_model="deepseek-upstream",
            display_name="DeepSeek Chat",
        )
        lite_id = create_model(
            conn,
            org_id=org_id,
            name="deepseek-lite",
            provider="deepseek",
            upstream_url=UPSTREAM_LITE,
            upstream_model="deepseek-lite-upstream",
        )
        token = issue_session(conn, user_id, idp="local", ttl_seconds=3600).token
    return {
        "org_id": org_id,
        "user_id": user_id,
        "token": token,
        "chat_id": chat_id,
        "lite_id": lite_id,
    }


def _response(with_usage: bool = True) -> dict:
    response = {"choices": [{"message": {"role": "assistant", "content": "hi"}}]}
    if with_usage:
        response["usage"] = {"prompt_tokens": 11, "completion_tokens": 7}
    return response


def _post(client: TestClient, token: str, body: dict | None = None, request_id: str = "req-1"):
    payload = body or {
        "model": "deepseek-chat",
        "messages": [{"role": "user", "content": "hello"}],
    }
    return client.post(
        "/v1/chat/completions",
        json=payload,
        headers={"Authorization": f"Bearer {token}", "X-Request-Id": request_id},
    )


def _usage_rows(database: Database) -> list[tuple]:
    with database.connect() as conn:
        return conn.execute(
            """
            SELECT user_id, model, input_tokens, output_tokens, requests, tool_calls,
                   request_id, usage_source, estimated, credential_id
            FROM usage_records ORDER BY rowid
            """
        ).fetchall()


def _inflight(database: Database) -> int:
    with database.connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM inflight_requests").fetchone()[0]


class _FakeStream:
    def __init__(self, chunks: list[bytes], status_code: int = 200) -> None:
        self.status_code = status_code
        self._chunks = chunks
        self.closed = False

    async def aiter_bytes(self):
        for chunk in self._chunks:
            yield chunk

    async def read(self) -> bytes:
        return b"".join(self._chunks)

    async def aclose(self) -> None:
        self.closed = True


class _FakeOpener:
    def __init__(self, stream: _FakeStream) -> None:
        self.stream = stream
        self.calls: list[tuple[str, dict, dict]] = []

    async def open(self, url: str, payload: dict, headers: dict) -> _FakeStream:
        self.calls.append((url, payload, headers))
        return self.stream


def test_chat_routes_to_catalog_upstream_with_pool_key_and_meters(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    seen: list[tuple[str, dict, dict]] = []

    def transport(url: str, payload: dict, headers: dict) -> dict:
        seen.append((url, payload, headers))
        return _response()

    with TestClient(create_app(config, gateway_transport=transport)) as client:
        response = _post(client, seeded["token"])

    assert response.status_code == 200
    assert response.json() == _response()
    assert len(seen) == 1
    url, payload, headers = seen[0]
    assert url == UPSTREAM_CHAT
    assert payload["model"] == "deepseek-upstream"  # catalog alias -> upstream model id
    assert payload["messages"] == [{"role": "user", "content": "hello"}]
    assert headers == {"Authorization": "Bearer sk-pool-0000"}

    rows = _usage_rows(database)
    assert len(rows) == 1
    user_id, model, input_tokens, output_tokens, requests, tool_calls, request_id, source, estimated, credential_id = rows[0]
    assert (user_id, model, input_tokens, output_tokens, requests, request_id) == (
        seeded["user_id"], "deepseek-chat", 11, 7, 1, "req-1"
    )
    assert (source, estimated) == ("provider", 0)
    assert credential_id is not None
    assert _inflight(database) == 0
    with database.connect() as conn:
        assert conn.execute("SELECT use_count FROM credentials").fetchone()[0] == 1


def test_v1_models_is_the_distribution_surface_scoped_to_the_callers_org(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    with database.connect() as conn, conn:
        set_model_status(conn, org_id=seeded["org_id"], model_id=seeded["lite_id"], status="disabled")
        other_org = create_organization(conn, "Globex")
        create_model(
            conn,
            org_id=other_org,
            name="globex-only",
            provider="deepseek",
            upstream_url=UPSTREAM_CHAT,
        )
        roleless = create_user(conn, seeded["org_id"], "norole")
        roleless_token = issue_session(conn, roleless, idp="local", ttl_seconds=3600).token

    with TestClient(create_app(config)) as client:
        headers = {"Authorization": f"Bearer {seeded['token']}"}
        listed = client.get("/v1/models", headers=headers)
        assert listed.status_code == 200
        body = listed.json()
        assert body["object"] == "list"
        assert [item["id"] for item in body["data"]] == ["deepseek-chat"]
        assert body["data"][0]["object"] == "model"
        assert body["data"][0]["owned_by"] == "deepseek"
        assert body["data"][0]["display_name"] == "DeepSeek Chat"
        assert client.get("/v1/models").status_code == 401
        denied = client.get(
            "/v1/models", headers={"Authorization": f"Bearer {roleless_token}"}
        )
        assert denied.status_code == 403


def test_unknown_and_disabled_models_are_rejected_before_forwarding(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    with database.connect() as conn, conn:
        set_model_status(conn, org_id=seeded["org_id"], model_id=seeded["lite_id"], status="disabled")
    calls: list[int] = []

    def transport(url: str, payload: dict, headers: dict) -> dict:
        calls.append(1)
        return _response()

    with TestClient(create_app(config, gateway_transport=transport)) as client:
        assert _post(client, seeded["token"], {"model": "no-such-model", "messages": []}).status_code == 404
        assert _post(client, seeded["token"], {"model": "deepseek-lite", "messages": []}).status_code == 404
        missing = client.post(
            "/v1/chat/completions",
            json={"messages": []},
            headers={"Authorization": f"Bearer {seeded['token']}"},
        )
        assert missing.status_code == 400
        assert missing.json()["detail"] == "model is required"

    assert calls == []
    assert _inflight(database) == 0
    with database.connect() as conn:
        assert conn.execute("SELECT use_count FROM credentials").fetchone()[0] == 0


def test_period_quota_blocks_then_degrades_through_the_catalog(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    seen: list[tuple[str, str]] = []

    def transport(url: str, payload: dict, headers: dict) -> dict:
        seen.append((url, payload["model"]))
        return _response()

    with database.connect() as conn, conn:
        upsert_policy(
            conn,
            scope="user",
            scope_id=seeded["user_id"],
            period="day",
            token_limit=10,
            overflow_action="block",
        )

    with TestClient(create_app(config, gateway_transport=transport)) as client:
        assert _post(client, seeded["token"], request_id="req-1").status_code == 200
        blocked = _post(client, seeded["token"], request_id="req-2")
        assert blocked.status_code == 429
        assert blocked.json()["detail"]["error"] == "period quota exceeded"

        with database.connect() as conn, conn:
            upsert_policy(
                conn,
                scope="user",
                scope_id=seeded["user_id"],
                period="day",
                token_limit=10,
                overflow_action="degrade",
                degrade_model="deepseek-lite",
            )
        degraded = _post(client, seeded["token"], request_id="req-3")
        assert degraded.status_code == 200

        with database.connect() as conn, conn:
            upsert_policy(
                conn,
                scope="user",
                scope_id=seeded["user_id"],
                period="day",
                token_limit=10,
                overflow_action="degrade",
                degrade_model="not-in-catalog",
            )
        missing = _post(client, seeded["token"], request_id="req-4")
        assert missing.status_code == 500
        assert missing.json()["detail"] == "degrade policy is missing a target model"

    # The degrade target is resolved through the catalog to its own upstream.
    assert seen == [
        (UPSTREAM_CHAT, "deepseek-upstream"),
        (UPSTREAM_LITE, "deepseek-lite-upstream"),
    ]
    assert [row[1] for row in _usage_rows(database)] == ["deepseek-chat", "deepseek-lite"]
    assert _inflight(database) == 0


def test_concurrency_limit_returns_429_without_forwarding(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    with database.connect() as conn, conn:
        upsert_policy(
            conn,
            scope="user",
            scope_id=seeded["user_id"],
            period="day",
            concurrency_limit=1,
        )
        begin_request(
            conn,
            request_id="inflight-1",
            org_id=seeded["org_id"],
            user_id=seeded["user_id"],
            model="deepseek-chat",
        )
    calls: list[int] = []

    def transport(url: str, payload: dict, headers: dict) -> dict:
        calls.append(1)
        return _response()

    with TestClient(create_app(config, gateway_transport=transport)) as client:
        response = _post(client, seeded["token"], request_id="req-x")

    assert response.status_code == 429
    assert response.json()["detail"]["error"] == "concurrency quota exceeded"
    assert calls == []


def test_missing_provider_credentials_returns_503(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    with database.connect() as conn, conn:
        create_model(
            conn,
            org_id=seeded["org_id"],
            name="orphan-model",
            provider="anthropic",
            upstream_url=UPSTREAM_CHAT,
        )

    with TestClient(create_app(config, gateway_transport=lambda *a: _response())) as client:
        response = _post(client, seeded["token"], {"model": "orphan-model", "messages": []})

    assert response.status_code == 503
    assert _inflight(database) == 0


def test_upstream_failure_returns_502_and_releases_the_slot(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)

    def transport(url: str, payload: dict, headers: dict) -> dict:
        raise OSError("connection refused")

    with TestClient(create_app(config, gateway_transport=transport)) as client:
        response = _post(client, seeded["token"], request_id="req-fail")

    assert response.status_code == 502
    assert response.json()["detail"] == "upstream model endpoint failed"
    assert _inflight(database) == 0
    assert _usage_rows(database) == []


def test_streaming_relays_sse_and_meters_provider_usage(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    stream = _FakeStream(
        [
            b'data: {"id":"c1","choices":[{"delta":{"content":"h"}}]}\n\n',
            b'data: {"id":"c1","choices":[],"usage":{"prompt_tokens":5,"completion_tokens":3}}\n\n',
            b"data: [DONE]\n\n",
        ]
    )
    opener = _FakeOpener(stream)

    with TestClient(create_app(config, gateway_stream_opener=opener)) as client:
        response = client.post(
            "/v1/chat/completions",
            json={
                "model": "deepseek-chat",
                "stream": True,
                "messages": [{"role": "user", "content": "hi"}],
            },
            headers={
                "Authorization": f"Bearer {seeded['token']}",
                "X-Request-Id": "req-s1",
            },
        )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "data: [DONE]" in response.text
    assert stream.closed
    assert len(opener.calls) == 1
    url, payload, headers = opener.calls[0]
    assert url == UPSTREAM_CHAT
    assert payload["model"] == "deepseek-upstream"
    assert payload["stream"] is True
    assert payload["stream_options"]["include_usage"] is True
    assert headers["Authorization"] == "Bearer sk-pool-0000"

    rows = _usage_rows(database)
    assert len(rows) == 1
    user_id, model, input_tokens, output_tokens, requests, _tools, request_id, source, estimated, credential_id = rows[0]
    assert (user_id, model, input_tokens, output_tokens, requests, request_id) == (
        seeded["user_id"], "deepseek-chat", 5, 3, 1, "req-s1"
    )
    assert (source, estimated) == ("provider", 0)
    assert credential_id is not None
    assert _inflight(database) == 0


def test_stream_without_usage_is_metered_as_estimated(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    stream = _FakeStream(
        [b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n', b"data: [DONE]\n\n"]
    )

    with TestClient(create_app(config, gateway_stream_opener=_FakeOpener(stream))) as client:
        response = client.post(
            "/v1/chat/completions",
            json={"model": "deepseek-chat", "stream": True, "messages": []},
            headers={"Authorization": f"Bearer {seeded['token']}", "X-Request-Id": "req-s2"},
        )

    assert response.status_code == 200
    rows = _usage_rows(database)
    assert len(rows) == 1
    assert rows[0][1] == "deepseek-chat"
    assert (rows[0][2], rows[0][3]) == (0, 0)
    assert (rows[0][7], rows[0][8]) == ("estimated", 1)
    assert _inflight(database) == 0


def test_streaming_upstream_error_returns_502_and_releases_the_slot(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    stream = _FakeStream([b'{"error":"boom"}'], status_code=500)

    with TestClient(create_app(config, gateway_stream_opener=_FakeOpener(stream))) as client:
        response = client.post(
            "/v1/chat/completions",
            json={"model": "deepseek-chat", "stream": True, "messages": []},
            headers={"Authorization": f"Bearer {seeded['token']}", "X-Request-Id": "req-s3"},
        )

    assert response.status_code == 502
    assert "upstream model endpoint failed" in response.json()["detail"]
    assert stream.closed
    assert _inflight(database) == 0
    assert _usage_rows(database) == []


def test_role_visibility_hides_models_from_users_without_a_matching_role(
    config: ControlPlaneConfig, database: Database
) -> None:
    seeded = _seed(database, config)
    with database.connect() as conn, conn:
        set_model_visible_roles(
            conn,
            org_id=seeded["org_id"],
            model_id=seeded["lite_id"],
            roles=["builtin:org_admin"],
        )
        boss_id = create_user(conn, seeded["org_id"], "boss")
        assign_role(conn, boss_id, "builtin:org_admin")
        boss_token = issue_session(conn, boss_id, idp="local", ttl_seconds=3600).token
    calls: list[str] = []

    def transport(url: str, payload: dict, headers: dict) -> dict:
        calls.append(payload["model"])
        return _response()

    with TestClient(create_app(config, gateway_transport=transport)) as client:
        alice_headers = {"Authorization": f"Bearer {seeded['token']}"}
        listed = client.get("/v1/models", headers=alice_headers).json()
        assert [item["id"] for item in listed["data"]] == ["deepseek-chat"]
        hidden = client.post(
            "/v1/chat/completions",
            json={"model": "deepseek-lite", "messages": []},
            headers={**alice_headers, "X-Request-Id": "req-h"},
        )
        assert hidden.status_code == 404

        boss_headers = {"Authorization": f"Bearer {boss_token}"}
        boss_listed = client.get("/v1/models", headers=boss_headers).json()
        assert [item["id"] for item in boss_listed["data"]] == ["deepseek-chat", "deepseek-lite"]
        visible = client.post(
            "/v1/chat/completions",
            json={"model": "deepseek-lite", "messages": []},
            headers={**boss_headers, "X-Request-Id": "req-b"},
        )
        assert visible.status_code == 200

    assert calls == ["deepseek-lite-upstream"]
    assert [row[1] for row in _usage_rows(database)] == ["deepseek-lite"]
    assert _inflight(database) == 0
