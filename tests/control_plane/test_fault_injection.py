"""Fault injection: fail-closed admission, fail-open metering, reconciliation (R10.6)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database
from control_plane.credentials import CredentialCipher, acquire_credential, add_credential
from control_plane.quota_proxy import create_proxy_app
from control_plane.rbac import create_organization, create_user
from control_plane.sessions import issue_session
from control_plane.usage import UsageSummary, reconcile_credentials, record_usage


@pytest.fixture
def config(tmp_path: Path) -> ControlPlaneConfig:
    return ControlPlaneConfig(
        database_path=tmp_path / "cp.db",
        credential_encryption_key=Fernet.generate_key().decode("ascii"),
    )


@pytest.fixture
def seeded(config: ControlPlaneConfig) -> tuple[Database, str, str]:
    database = Database(config.database_path)
    database.initialize()
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme", org_id="org-acme")
        user_id = create_user(conn, org_id, "alice")
        add_credential(
            conn,
            CredentialCipher(config.credential_encryption_key),
            org_id=org_id,
            provider="openai",
            label="k0",
            secret="sk-pool-0000",
        )
        token = issue_session(conn, user_id, idp="local", ttl_seconds=3600).token
    return database, org_id, token


def _client(config: ControlPlaneConfig, transport) -> TestClient:
    return TestClient(
        create_proxy_app(
            config, upstream_url="https://llm.example.com/v1/chat/completions", transport=transport
        ),
        raise_server_exceptions=False,
    )


def _post(client: TestClient, token: str):
    return client.post(
        "/v1/chat/completions",
        json={"model": "gpt", "messages": []},
        headers={"Authorization": f"Bearer {token}"},
    )


def test_quota_store_failure_never_forwards(config: ControlPlaneConfig, seeded, monkeypatch) -> None:
    _database, _org_id, token = seeded
    called = []
    monkeypatch.setattr(
        "control_plane.quota_proxy.check_concurrency",
        lambda conn, user_id: (_ for _ in ()).throw(sqlite3.Error("quota store down")),
    )
    with _client(config, lambda *args: called.append(args) or {}) as client:
        response = _post(client, token)
    assert response.status_code == 500
    assert called == []  # fail-closed: nothing reached the provider


def test_session_store_failure_never_forwards(config: ControlPlaneConfig, seeded, monkeypatch) -> None:
    _database, _org_id, token = seeded
    called = []
    monkeypatch.setattr(
        "control_plane.quota_proxy.verify_session",
        lambda conn, token: (_ for _ in ()).throw(sqlite3.Error("session store down")),
    )
    with _client(config, lambda *args: called.append(args) or {}) as client:
        response = _post(client, token)
    assert response.status_code == 500
    assert called == []


def test_metering_failure_is_fail_open_with_alert(
    config: ControlPlaneConfig, seeded, monkeypatch, caplog
) -> None:
    database, _org_id, token = seeded
    monkeypatch.setattr(
        "control_plane.quota_proxy.record_usage",
        lambda *args, **kwargs: (_ for _ in ()).throw(sqlite3.Error("usage store down")),
    )
    with _client(config, lambda *args: {"usage": {"prompt_tokens": 3, "completion_tokens": 2}}) as client:
        response = _post(client, token)
    assert response.status_code == 200  # completed upstream response is not dropped
    assert any("metering failed" in record.message for record in caplog.records)
    with database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM inflight_requests").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM usage_records").fetchone()[0] == 0


def test_reconcile_credentials_surfaces_metering_gap(seeded, config: ControlPlaneConfig) -> None:
    database, org_id, _token = seeded
    cipher = CredentialCipher(config.credential_encryption_key)
    with database.connect() as conn, conn:
        credential = acquire_credential(conn, cipher, org_id=org_id, provider="openai")
        # A completed request whose metering was lost: checkout without a record.
        gaps = reconcile_credentials(conn, org_id)
        assert gaps[0]["checkouts"] == 1 and gaps[0]["metered_records"] == 0
        assert gaps[0]["gap"] == 1

        user_id = conn.execute("SELECT id FROM users").fetchone()[0]
        record_usage(
            conn,
            request_id="req-1",
            org_id=org_id,
            user_id=user_id,
            model="gpt",
            summary=UsageSummary(1, 1, 0, "provider", False),
            credential_id=credential.credential_id,
        )
        assert reconcile_credentials(conn, org_id)[0]["gap"] == 0
