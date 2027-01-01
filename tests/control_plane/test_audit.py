"""Audit chain integrity, WORM enforcement, search/export, and auth wiring."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.audit import events_csv, record_event, search_events, verify_chain
from control_plane.auth import AuthService
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.security import hash_password
from control_plane.sessions import issue_session


@pytest.fixture
def database(tmp_path: Path) -> Database:
    store = Database(tmp_path / "control-plane.db")
    store.initialize()
    return store


def test_hash_chain_links_and_append_only_triggers(database: Database) -> None:
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        alice = create_user(conn, org_id, "alice")
        first = record_event(conn, action="auth.login", actor_id=alice, org_id=org_id)
        second = record_event(
            conn, action="quota.change", actor_id=alice, org_id=org_id,
            target="policy-1", detail={"limit": 50},
        )
        rows = conn.execute(
            "SELECT id, prev_hash, hash FROM audit_events ORDER BY rowid"
        ).fetchall()

        assert rows[0][0] == first and rows[0][1] == "0" * 64
        assert rows[1][0] == second and rows[1][1] == rows[0][2]
        assert verify_chain(conn).ok

        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("UPDATE audit_events SET action = 'x' WHERE id = ?", (first,))
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM audit_events WHERE id = ?", (first,))


def test_verify_chain_detects_tamper_even_if_triggers_are_dropped(
    database: Database,
) -> None:
    with database.connect() as conn, conn:
        record_event(conn, action="auth.login", detail={"idp": "local"})
        victim = record_event(conn, action="credential.issue", target="cred-1")
        record_event(conn, action="auth.logout")
        assert verify_chain(conn).ok

        # Simulate a privileged attacker bypassing the WORM triggers.
        conn.execute("DROP TRIGGER audit_events_no_update")
        conn.execute("UPDATE audit_events SET detail_json = '{\"forged\":1}' WHERE id = ?", (victim,))
        result = verify_chain(conn)
        assert not result.ok and result.broken_event_id == victim


def test_search_filters_and_csv_export(database: Database) -> None:
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        alice = create_user(conn, org_id, "alice")
        bob = create_user(conn, org_id, "bob")
        record_event(
            conn, action="auth.login", actor_id=alice, org_id=org_id,
            ts=datetime(2026, 12, 14, 9, 0, tzinfo=UTC),
        )
        record_event(
            conn, action="quota.change", actor_id=bob, org_id=org_id, target="p1",
            ts=datetime(2026, 12, 14, 10, 0, tzinfo=UTC),
        )

        alice_events = search_events(conn, actor_id=alice)
        assert len(alice_events) == 1 and alice_events[0]["action"] == "auth.login"
        by_action = search_events(conn, action="quota.change")
        assert len(by_action) == 1 and by_action[0]["actor_id"] == bob
        ranged = search_events(conn, start="2026-12-14T09:30", end="2026-12-14T23:59")
        assert [event["action"] for event in ranged] == ["quota.change"]

        csv_text = events_csv(search_events(conn))
    assert csv_text.splitlines()[0] == "id,ts,actor_id,org_id,action,target,detail_json,hash"
    assert "quota.change" in csv_text and "auth.login" in csv_text


def test_login_logout_and_provision_write_audit_events(database: Database) -> None:
    service = AuthService(ControlPlaneConfig())
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        alice = create_user(conn, org_id, "alice", password_hash=hash_password("s3cret"))
        service.local_login(conn, org="Acme", username="alice", password="s3cret")
        events = search_events(conn, action="auth.login")
        assert len(events) == 1
        assert events[0]["actor_id"] == alice and events[0]["detail"] == {"idp": "local"}


def test_audit_api_requires_audit_view_and_enforces_org_boundary(
    tmp_path: Path,
) -> None:
    config = ControlPlaneConfig(database_path=tmp_path / "cp.db")
    database = Database(config.database_path)
    database.initialize()
    with database.connect() as conn, conn:
        acme = create_organization(conn, "Acme", org_id="org-acme")
        beta = create_organization(conn, "Beta", org_id="org-beta")
        auditor = create_user(conn, acme, "auditor")
        plain = create_user(conn, acme, "plain")
        root = create_user(conn, acme, "root")
        assign_role(conn, auditor, "builtin:auditor")
        assign_role(conn, root, "builtin:platform_admin")
        record_event(conn, action="auth.login", actor_id=auditor, org_id=acme)
        record_event(conn, action="auth.login", actor_id=root, org_id=beta)

        def token_for(user_id: str) -> str:
            return issue_session(conn, user_id, idp="local", ttl_seconds=3600).token

        auditor_token, plain_token, root_token = (
            token_for(auditor), token_for(plain), token_for(root)
        )

    with TestClient(create_app(config)) as client:
        assert client.get("/audit/search").status_code == 401
        assert client.get(
            "/audit/search", headers={"Authorization": f"Bearer {plain_token}"}
        ).status_code == 403

        ok = client.get("/audit/search", headers={"Authorization": f"Bearer {auditor_token}"})
        assert ok.status_code == 200
        assert ok.json()["count"] == 1  # only own-org events

        cross = client.get(
            "/audit/search",
            params={"org_id": "org-beta"},
            headers={"Authorization": f"Bearer {auditor_token}"},
        )
        assert cross.status_code == 403
        root_view = client.get(
            "/audit/search",
            params={"org_id": "org-beta"},
            headers={"Authorization": f"Bearer {root_token}"},
        )
        assert root_view.status_code == 200 and root_view.json()["count"] == 1

        csv_response = client.get(
            "/audit/search",
            params={"format": "csv"},
            headers={"Authorization": f"Bearer {auditor_token}"},
        )
        assert csv_response.headers["content-type"].startswith("text/csv")
        assert "auth.login" in csv_response.text

        integrity = client.get(
            "/audit/integrity", headers={"Authorization": f"Bearer {auditor_token}"}
        )
        assert integrity.status_code == 200 and integrity.json()["ok"] is True


def test_initiator_fields_land_in_detail_and_chain_stays_verifiable(
    database: Database,
) -> None:
    with database.connect() as conn, conn:
        record_event(
            conn,
            action="agent.action.legacy",
            actor_id="user-1",
            org_id="org-1",
        )  # no initiator fields: old event shape must not change
        record_event(
            conn,
            action="agent.action.gated",
            actor_id="user-1",
            org_id="org-1",
            target="agent_x",
            detail={"action": "tool.exec"},
            initiator_type="agent",
            initiator_id="agent_x",
            on_behalf_of="agent_x",
            agent_chain=["agent_x"],
            rule_hit="rule_1",
        )

    with database.connect() as conn:
        assert verify_chain(conn).ok
        legacy = search_events(conn, action="agent.action.legacy")[0]
        assert "initiator_type" not in legacy["detail"]
        gated = search_events(conn, action="agent.action.gated")[0]
        assert gated["detail"]["initiator_type"] == "agent"
        assert gated["detail"]["initiator_id"] == "agent_x"
        assert gated["detail"]["on_behalf_of"] == "agent_x"
        assert gated["detail"]["agent_chain"] == ["agent_x"]
        assert gated["detail"]["rule_hit"] == "rule_1"

        # The new filters slice by initiator type and by agent.
        assert search_events(conn, initiator_type="agent") == [gated]
        assert search_events(conn, agent_id="agent_x") == [gated]
        assert search_events(conn, initiator_type="user") == []
