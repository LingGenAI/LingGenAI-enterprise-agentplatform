"""End-to-end quota-proxy contracts: auth → gate → pool → forward → meter."""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database
from control_plane.agent_tokens import issue_agent_token, revoke_agent_token
from control_plane.agents import register_agent, transition_agent
from control_plane.credentials import CredentialCipher, add_credential
from control_plane.quota import begin_request, check_concurrency, upsert_policy
from control_plane.quota_proxy import create_proxy_app
from control_plane.license import LicenseService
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


def _seed_user(database: Database, config: ControlPlaneConfig) -> tuple[str, str, str]:
    cipher = CredentialCipher(config.credential_encryption_key)
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        user_id = create_user(conn, org_id, "alice")
        add_credential(
            conn,
            cipher,
            org_id=org_id,
            provider="openai",
            label="key-0",
            secret="sk-pool-0000",
        )
        token = issue_session(conn, user_id, idp="local", ttl_seconds=3600).token
    return org_id, user_id, token


def _client(config: ControlPlaneConfig, transport) -> TestClient:
    return TestClient(
        create_proxy_app(
            config,
            upstream_url="https://llm.example.com/v1/chat/completions",
            transport=transport,
        )
    )


def _payload(model: str = "gpt-test") -> dict:
    return {"model": model, "messages": [{"role": "user", "content": "hello"}]}


def _response(with_usage: bool = True) -> dict:
    response = {
        "choices": [
            {"message": {"role": "assistant", "content": "hi", "tool_calls": [{"id": "t1"}]}}
        ]
    }
    if with_usage:
        response["usage"] = {"prompt_tokens": 11, "completion_tokens": 7}
    return response


def _post(client: TestClient, token: str, request_id: str = "req-1", **overrides):
    return client.post(
        "/v1/chat/completions",
        json={**_payload(), **overrides},
        headers={"Authorization": f"Bearer {token}", "X-Request-Id": request_id},
    )


def test_full_path_uses_pool_key_and_meters_provider_usage_once_per_request(
    config: ControlPlaneConfig, database: Database
) -> None:
    _org_id, user_id, token = _seed_user(database, config)
    seen: list[tuple[str, dict, dict]] = []

    def transport(url: str, payload: dict, headers: dict) -> dict:
        seen.append((url, payload, headers))
        return _response()

    with _client(config, transport) as client:
        assert client.get("/health").json() == {"status": "ok"}
        # The client retries with the same request_id after a dropped response.
        for _ in range(2):
            assert _post(client, token).status_code == 200

    assert len(seen) == 2  # both attempts reached the upstream
    assert seen[0][2]["Authorization"] == "Bearer sk-pool-0000"

    with database.connect() as conn:
        rows = conn.execute(
            """
            SELECT user_id, model, input_tokens, output_tokens, requests, tool_calls,
                   request_id, usage_source, estimated, credential_id
            FROM usage_records
            """
        ).fetchall()
        assert len(rows) == 1  # idempotent: the retry is not double-billed
        assert rows[0][:9] == (user_id, "gpt-test", 11, 7, 1, 1, "req-1", "provider", 0)
        assert rows[0][9] is not None
        assert conn.execute("SELECT COUNT(*) FROM inflight_requests").fetchone()[0] == 0
        assert conn.execute("SELECT use_count FROM credentials").fetchone()[0] == 2


def test_auth_validation_rejects_missing_and_unknown_tokens(
    config: ControlPlaneConfig, database: Database
) -> None:
    _seed_user(database, config)
    with _client(config, lambda url, payload, headers: _response()) as client:
        assert client.post("/v1/chat/completions", json=_payload()).status_code == 401
        bad = client.post(
            "/v1/chat/completions",
            json=_payload(),
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert bad.status_code == 401
        no_model = client.post(
            "/v1/chat/completions",
            json={"messages": []},
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert no_model.status_code == 401


def test_streaming_uses_the_stream_transport_not_the_buffered_one(
    config: ControlPlaneConfig, database: Database
) -> None:
    """Streaming is proxied as SSE, never silently buffered by ``transport``."""

    _org_id, _user_id, token = _seed_user(database, config)

    def forbidden_buffered_transport(url, payload, headers):
        raise AssertionError("a streaming request must not use the buffered transport")

    def stream_transport(url, payload, headers):
        yield 'data: {"choices": [{"delta": {"content": "hi"}}], "usage": {"prompt_tokens": 3, "completion_tokens": 1}}\n\n'
        yield "data: [DONE]\n\n"

    with TestClient(
        create_proxy_app(
            config,
            upstream_url="https://llm.example.com/v1/chat/completions",
            transport=forbidden_buffered_transport,
            stream_transport=stream_transport,
        )
    ) as client:
        response = _post(client, token, request_id="req-stream-contract", stream=True)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert "[DONE]" in response.text

    with database.connect() as conn:
        row = conn.execute(
            "SELECT input_tokens, output_tokens, usage_source FROM usage_records"
        ).fetchone()
        assert row == (3, 1, "provider")


def test_concurrency_gate_returns_429_with_usage_link(
    config: ControlPlaneConfig, database: Database
) -> None:
    org_id, user_id, token = _seed_user(database, config)
    with _client(config, lambda url, payload, headers: _response()) as client:
        # Occupy the slot AFTER startup: lifespan legitimately clears stale
        # in-flight rows left over from a previous process.
        with database.connect() as conn, conn:
            upsert_policy(conn, scope="user", scope_id=user_id, period="concurrent", concurrency_limit=1)
            begin_request(
                conn,
                request_id="req-existing",
                org_id=org_id,
                user_id=user_id,
                model="gpt-test",
            )
            assert check_concurrency(conn, user_id) is not None
        response = _post(client, token)
    assert response.status_code == 429
    detail = response.json()["detail"]
    assert detail["scope"] == "user" and detail["limit"] == 1
    assert detail["usage_url"] == "/usage"


def test_period_block_returns_429_and_degrade_rewrites_model(
    config: ControlPlaneConfig, database: Database
) -> None:
    _org_id, user_id, token = _seed_user(database, config)
    with database.connect() as conn, conn:
        upsert_policy(conn, scope="user", scope_id=user_id, period="day", token_limit=10)

    with _client(config, lambda url, payload, headers: _response()) as client:
        # First request fills the day budget (11 + 7 = 18 >= 10 for the next one).
        assert _post(client, token, request_id="req-fill").status_code == 200
        blocked = _post(client, token, request_id="req-blocked")
        assert blocked.status_code == 429
        detail = blocked.json()["detail"]
        assert detail["period"] == "day" and detail["usage_url"] == "/usage"
        assert detail["current"] == 18

        # Switching the policy to degrade lets traffic through on the cheap model.
        with database.connect() as conn, conn:
            upsert_policy(
                conn, scope="user", scope_id=user_id, period="day", token_limit=10,
                overflow_action="degrade", degrade_model="gpt-cheap",
            )
        degraded = _post(client, token, request_id="req-degraded")
        assert degraded.status_code == 200

    with database.connect() as conn:
        last = conn.execute(
            "SELECT model FROM usage_records WHERE request_id = 'req-degraded'"
        ).fetchone()
        assert last[0] == "gpt-cheap"
        assert conn.execute(
            "SELECT COUNT(*) FROM usage_records WHERE request_id = 'req-blocked'"
        ).fetchone()[0] == 0


def test_empty_pool_is_a_503(config: ControlPlaneConfig, database: Database) -> None:
    cipher = CredentialCipher(config.credential_encryption_key)
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        user_id = create_user(conn, org_id, "alice")
        token = issue_session(conn, user_id, idp="local", ttl_seconds=3600).token
        add_credential(
            conn, cipher, org_id=org_id, provider="another-provider", label="x", secret="sk-x-0000"
        )

    with _client(config, lambda url, payload, headers: _response()) as client:
        response = _post(client, token)
    assert response.status_code == 503
    with database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM inflight_requests").fetchone()[0] == 0


def test_upstream_failure_releases_slot_and_meters_nothing(
    config: ControlPlaneConfig, database: Database
) -> None:
    _org_id, _user_id, token = _seed_user(database, config)

    def failing(url: str, payload: dict, headers: dict) -> dict:
        raise OSError("connection reset")

    with _client(config, failing) as client:
        response = _post(client, token)
    assert response.status_code == 502
    with database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM usage_records").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM inflight_requests").fetchone()[0] == 0


def test_missing_usage_is_marked_estimated_not_exact(
    config: ControlPlaneConfig, database: Database
) -> None:
    _org_id, _user_id, token = _seed_user(database, config)
    with _client(config, lambda url, payload, headers: _response(with_usage=False)) as client:
        response = _post(client, token)
    assert response.status_code == 200
    with database.connect() as conn:
        row = conn.execute(
            "SELECT usage_source, estimated, input_tokens, output_tokens FROM usage_records"
        ).fetchone()
    assert row == ("estimated", 1, 0, 0)


def _seed_agent_token(database: Database, config: ControlPlaneConfig) -> tuple[str, str, str]:
    """Org + owner + active agent with a live token; returns (org, owner, token)."""

    cipher = CredentialCipher(config.credential_encryption_key)
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        owner_id = create_user(conn, org_id, "owner")
        approver_id = create_user(conn, org_id, "gatekeeper")
        add_credential(
            conn, cipher, org_id=org_id, provider="openai", label="key-0", secret="sk-pool-0000"
        )
        agent = register_agent(conn, org_id=org_id, name="Ops Bot", owner_id=owner_id)
        for to_state, actor in (
            ("registered", owner_id),
            ("approved", approver_id),  # separation of duties: not the owner
            ("active", owner_id),
        ):
            transition_agent(
                conn, agent.id, org_id=org_id, to_state=to_state, actor_id=actor
            )
        issued = issue_agent_token(
            conn, org_id=org_id, agent_id=agent.id, issued_by=owner_id
        )
    return org_id, owner_id, issued.token


def test_agent_token_admits_and_meters_with_agent_id(
    config: ControlPlaneConfig, database: Database
) -> None:
    org_id, owner_id, token = _seed_agent_token(database, config)

    with _client(config, lambda url, payload, headers: _response()) as client:
        assert _post(client, token, request_id="req-agent").status_code == 200

    with database.connect() as conn:
        row = conn.execute(
            "SELECT user_id, org_id, agent_id FROM usage_records WHERE request_id = 'req-agent'"
        ).fetchone()
        assert row[0] == owner_id  # quotas judge the accountable owner
        assert row[1] == org_id
        assert row[2] is not None  # usage carries the agent dimension
        agent_row = conn.execute("SELECT id FROM agents").fetchone()
        assert row[2] == agent_row[0]


def test_revoked_and_bogus_agent_tokens_are_rejected(
    config: ControlPlaneConfig, database: Database
) -> None:
    _org, _owner, token = _seed_agent_token(database, config)
    with database.connect() as conn, conn:
        revoke_agent_token(
            conn,
            org_id=_org,
            token_id=conn.execute(
                "SELECT id FROM agent_tokens LIMIT 1"
            ).fetchone()[0],
        )

    with _client(config, lambda url, payload, headers: _response()) as client:
        assert _post(client, "agt_totally-made-up").status_code == 401
        revoked = _post(client, token, request_id="req-agent-revoked")
        assert revoked.status_code == 401
    with database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM usage_records").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM inflight_requests").fetchone()[0] == 0


def test_expired_license_is_refused_before_forwarding(
    config: ControlPlaneConfig, database: Database
) -> None:
    _org_id, _user_id, token = _seed_user(database, config)
    calls: list[str] = []

    def transport(url: str, payload: dict, headers: dict) -> dict:
        calls.append(url)
        return _response()

    expired = LicenseService(None, trial_days=-1)
    with TestClient(
        create_proxy_app(
            config,
            upstream_url="https://llm.example.com/v1/chat/completions",
            transport=transport,
            license_service=expired,
        )
    ) as client:
        response = _post(client, token)
    assert response.status_code == 403
    assert "许可不可用" in response.json()["detail"]
    assert calls == []
    with database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM inflight_requests").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM usage_records").fetchone()[0] == 0
