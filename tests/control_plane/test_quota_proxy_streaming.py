"""Streaming quota-proxy: SSE relay, usage metering and slot release."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database
from control_plane.credentials import CredentialCipher, add_credential
from control_plane.quota import upsert_policy
from control_plane.quota_proxy import QuotaProxy, create_proxy_app
from control_plane.rbac import create_organization, create_user
from control_plane.sessions import issue_session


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


def _seed(database: Database, config: ControlPlaneConfig) -> str:
    cipher = CredentialCipher(config.credential_encryption_key)
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        user_id = create_user(conn, org_id, "alice")
        add_credential(
            conn, cipher, org_id=org_id, provider="openai", label="key-0", secret="sk-pool-0000"
        )
        token = issue_session(conn, user_id, idp="local", ttl_seconds=3600).token
    return token


def _client(config: ControlPlaneConfig, transport, stream_transport) -> TestClient:
    return TestClient(
        create_proxy_app(
            config,
            upstream_url="https://llm.example.com/v1/chat/completions",
            transport=transport,
            stream_transport=stream_transport,
        )
    )


def _chunk(content: str, usage: dict | None = None) -> str:
    event = {"choices": [{"delta": {"content": content}}]}
    if usage is not None:
        event["usage"] = usage
    return f"data: {json.dumps(event)}\n\n"


def _stream_with_usage(url, payload, headers):
    assert headers["Authorization"] == "Bearer sk-pool-0000"
    assert payload["stream"] is True
    yield _chunk("Hel")
    yield _chunk("lo")
    yield _chunk("", usage={"prompt_tokens": 20, "completion_tokens": 5})
    yield "data: [DONE]\n\n"


def _stream_without_usage(url, payload, headers):
    yield _chunk("Hi")
    yield "data: [DONE]\n\n"


def test_stream_relays_sse_and_meters_provider_usage(
    config: ControlPlaneConfig, database: Database
) -> None:
    token = _seed(database, config)
    with _client(config, lambda *a: {}, _stream_with_usage) as client:
        response = client.post(
            "/v1/chat/completions",
            json={"model": "gpt-test", "stream": True, "messages": []},
            headers={"Authorization": f"Bearer {token}", "X-Request-Id": "req-stream-1"},
        )
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/event-stream")
        body = response.text
        assert "Hel" in body and "lo" in body and "[DONE]" in body

    with database.connect() as conn:
        row = conn.execute(
            "SELECT model, input_tokens, output_tokens, usage_source, estimated FROM usage_records"
        ).fetchone()
        assert row == ("gpt-test", 20, 5, "provider", 0)
        assert conn.execute("SELECT COUNT(*) FROM inflight_requests").fetchone()[0] == 0


def test_stream_without_provider_usage_is_marked_estimated(
    config: ControlPlaneConfig, database: Database
) -> None:
    token = _seed(database, config)
    with _client(config, lambda *a: {}, _stream_without_usage) as client:
        response = client.post(
            "/v1/chat/completions",
            json={"model": "gpt-test", "stream": True, "messages": []},
            headers={"Authorization": f"Bearer {token}", "X-Request-Id": "req-stream-2"},
        )
        assert response.status_code == 200

    with database.connect() as conn:
        row = conn.execute(
            "SELECT usage_source, estimated, requests FROM usage_records"
        ).fetchone()
        assert row == ("estimated", 1, 1)
        assert conn.execute("SELECT COUNT(*) FROM inflight_requests").fetchone()[0] == 0


def test_stream_respects_quota_and_auth_gates(
    config: ControlPlaneConfig, database: Database
) -> None:
    token = _seed(database, config)
    with database.connect() as conn, conn:
        upsert_policy(
            conn,
            scope="org",
            scope_id=conn.execute("SELECT org_id FROM users").fetchone()[0],
            period="day",
            request_limit=1,
        )
    with _client(config, lambda *a: {"usage": {"prompt_tokens": 1, "completion_tokens": 1}}, _stream_with_usage) as client:
        # The first request spends the only allowed request of the period.
        first = client.post(
            "/v1/chat/completions",
            json={"model": "gpt-test", "messages": []},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert first.status_code == 200

        refused = client.post(
            "/v1/chat/completions",
            json={"model": "gpt-test", "stream": True, "messages": []},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert refused.status_code == 429

        missing = client.post(
            "/v1/chat/completions",
            json={"model": "gpt-test", "stream": True, "messages": []},
        )
        assert missing.status_code == 401

    with database.connect() as conn:
        # Only the first (non-streaming) request was metered; the refused
        # stream never reached the upstream and never occupied a slot.
        assert conn.execute("SELECT COUNT(*) FROM usage_records").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM inflight_requests").fetchone()[0] == 0


def test_abandoned_stream_releases_the_inflight_slot(
    config: ControlPlaneConfig, database: Database
) -> None:
    token = _seed(database, config)
    proxy = QuotaProxy(
        database,
        CredentialCipher(config.credential_encryption_key),
        upstream_url="https://llm.example.com/v1/chat/completions",
        provider="openai",
        transport=lambda *a: {},
        stream_transport=_stream_with_usage,
    )
    stream = proxy.handle_stream(
        token=token,
        payload={"model": "gpt-test", "stream": True, "messages": []},
        request_id="req-stream-3",
    )
    assert "Hel" in next(stream)
    with database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM inflight_requests").fetchone()[0] == 1

    # The client walks away mid-stream: the slot must not stay checked out.
    stream.close()
    with database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM inflight_requests").fetchone()[0] == 0
