"""Governance notifications: delivery, inbox flow, sweeper coupling (W13)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.agent_activity import sweep_inactive_agents
from control_plane.agents import register_agent, transition_agent
from control_plane.notifications import (
    NotificationError,
    broadcast_notification,
    list_notifications,
    mark_notification_read,
    notify,
    notify_agent_governance,
    unread_count,
)
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session


@pytest.fixture
def store(tmp_path: Path):
    db_path = tmp_path / "cp.db"
    database = Database(db_path)
    database.initialize()
    with database.connect() as conn, conn:
        org = create_organization(conn, "Acme", org_id="org-acme")
        create_user(conn, org, "owner", user_id="user-owner")
        create_user(conn, org, "admin", user_id="user-admin")
        create_user(conn, org, "plain", user_id="user-plain")
        assign_role(conn, "user-admin", "builtin:org_admin")
    return database, db_path, "org-acme"


def test_notify_agent_governance_dedupes_and_always_reaches_owner(store) -> None:
    database, _path, org = store
    with database.connect() as conn, conn:
        ids = notify_agent_governance(
            conn,
            org_id=org,
            agent_id="agent_1",
            owner_id="user-owner",
            kind="agent.inactivity_warning",
            title="智能体「Ops Bot」已 40 天无活动",
            detail={"idle_days": 40},
        )
    # owner (no role) + admin (org_admin ⇒ agents.manage); plain gets none.
    assert len(ids) == 2

    with database.connect() as conn:
        for recipient, expected in (("user-owner", 1), ("user-admin", 1), ("user-plain", 0)):
            assert unread_count(conn, recipient_id=recipient, org_id=org) == expected
        rows = list_notifications(conn, recipient_id="user-owner", org_id=org)
        assert rows[0]["kind"] == "agent.inactivity_warning"
        assert rows[0]["agent_id"] == "agent_1"
        assert rows[0]["detail"] == {"idle_days": 40}
        assert rows[0]["read_at"] is None

        # Read flow: only the recipient, once.
        assert mark_notification_read(
            conn, notification_id=rows[0]["id"], recipient_id="user-admin"
        ) is False  # not addressed to admin's copy
        assert mark_notification_read(
            conn, notification_id=rows[0]["id"], recipient_id="user-owner"
        )
        assert not mark_notification_read(
            conn, notification_id=rows[0]["id"], recipient_id="user-owner"
        )
        assert unread_count(conn, recipient_id="user-owner", org_id=org) == 0
        # Read notifications sink below unread ones.
        notify(conn, org_id=org, recipient_id="user-owner", kind="k2", title="second")
        refreshed = list_notifications(conn, recipient_id="user-owner", org_id=org)
        assert [row["read_at"] is None for row in refreshed] == [True, False]


def test_sweeper_delivers_notifications_to_owner_and_managers(store) -> None:
    database, _path, org = store
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    with database.connect() as conn, conn:
        register_agent(conn, org_id=org, name="Ghost Bot", owner_id="user-owner")
        row = conn.execute(
            "SELECT id FROM agents WHERE name = 'Ghost Bot'"
        ).fetchone()
        for to_state, actor in (
            ("registered", "user-owner"),
            ("approved", "user-admin"),
            ("active", "user-owner"),
        ):
            transition_agent(conn, row[0], org_id=org, to_state=to_state, actor_id=actor)
        # 40 days idle: the warn band.
        conn.execute(
            "UPDATE agents SET created_at = ? WHERE id = ?",
            ((now - timedelta(days=40)).isoformat(), row[0]),
        )

        result = sweep_inactive_agents(conn, warn_days=30, suspend_days=90, now=now)

    assert result["warned"] == [row[0]]
    with database.connect() as conn:
        for recipient in ("user-owner", "user-admin"):
            rows = list_notifications(conn, recipient_id=recipient, org_id=org)
            assert len(rows) == 1
            assert rows[0]["kind"] == "agent.inactivity_warning"
            assert "Ghost Bot" in rows[0]["title"]
        assert list_notifications(conn, recipient_id="user-plain", org_id=org) == []

    # Push past the suspend band: a second, different notification lands.
    with database.connect() as conn, conn:
        conn.execute(
            "UPDATE agents SET created_at = ? WHERE id = ?",
            ((now - timedelta(days=120)).isoformat(), row[0]),
        )
        again = sweep_inactive_agents(conn, warn_days=30, suspend_days=90, now=now)
    assert again["suspended"] == [row[0]]
    with database.connect() as conn:
        rows = list_notifications(conn, recipient_id="user-owner", org_id=org)
        kinds = [row["kind"] for row in rows]
        assert "agent.suspended_inactive" in kinds
        assert "agent.inactivity_warning" in kinds


def test_notification_api_scopes_to_the_recipient(store) -> None:
    _database, db_path, org = store
    del _database, org
    config = ControlPlaneConfig(database_path=db_path)
    with Database(db_path).connect() as conn, conn:
        notify(
            conn,
            org_id="org-acme",
            recipient_id="user-owner",
            kind="agent.inactivity_warning",
            title="智能体「X」已 45 天无活动",
            detail={"idle_days": 45},
        )
        tokens = {
            name: issue_session(conn, user_id, idp="local", ttl_seconds=3600).token
            for name, user_id in (
                ("owner", "user-owner"),
                ("plain", "user-plain"),
            )
        }
    with TestClient(create_app(config)) as client:
        assert client.get("/notifications").status_code == 401

        mine = client.get(
            "/notifications", headers={"Authorization": f"Bearer {tokens['owner']}"}
        )
        assert mine.status_code == 200
        body = mine.json()
        assert body["unread"] == 1
        assert body["notifications"][0]["title"].startswith("智能体")

        # Other members see their own (empty) inbox, not the owner's.
        empty = client.get(
            "/notifications", headers={"Authorization": f"Bearer {tokens['plain']}"}
        )
        assert empty.json() == {"notifications": [], "unread": 0}

        # Marking is recipient-only; a foreign id is a 404.
        note_id = body["notifications"][0]["id"]
        foreign = client.post(
            f"/notifications/{note_id}/read",
            headers={"Authorization": f"Bearer {tokens['plain']}"},
        )
        assert foreign.status_code == 404

        read = client.post(
            f"/notifications/{note_id}/read",
            headers={"Authorization": f"Bearer {tokens['owner']}"},
        )
        assert read.status_code == 200
        after = client.get(
            "/notifications", headers={"Authorization": f"Bearer {tokens['owner']}"}
        ).json()
        assert after["unread"] == 0
        assert after["notifications"][0]["read_at"] is not None


def test_broadcast_reaches_every_active_user_and_audits(store) -> None:
    """W32: an announcement lands in every ACTIVE inbox, sender included."""

    database, _path, org = store
    with database.connect() as conn, conn:
        # A disabled principal is skipped: no session to read it with.
        conn.execute(
            "UPDATE users SET status = 'disabled' WHERE id = 'user-plain'"
        )
        recipients = broadcast_notification(
            conn, org_id=org, actor_id="user-admin",
            title="维护窗口：今晚 22:00 停机升级",
            detail={"body": "预计 1 小时"},
        )
    assert sorted(recipients) == ["user-admin", "user-owner"]

    with database.connect() as conn:
        for recipient, expected in (
            ("user-owner", 1), ("user-admin", 1), ("user-plain", 0),
        ):
            assert unread_count(conn, recipient_id=recipient, org_id=org) == expected
        rows = list_notifications(conn, recipient_id="user-owner", org_id=org)
        assert rows[0]["kind"] == "announcement"
        assert rows[0]["title"] == "维护窗口：今晚 22:00 停机升级"
        assert rows[0]["detail"] == {"body": "预计 1 小时"}
        from control_plane.audit import search_events
        events = search_events(conn, action="announcement.sent")
        assert len(events) == 1
        assert events[0]["detail"]["recipients"] == 2

    # Title validation: empty and over-long are refused.
    with database.connect() as conn:
        with pytest.raises(NotificationError, match="must not be empty"):
            broadcast_notification(conn, org_id=org, actor_id="user-admin", title="  ")
        with pytest.raises(NotificationError, match="at most"):
            broadcast_notification(conn, org_id=org, actor_id="user-admin", title="长" * 201)


def test_announcement_api_requires_users_manage(store, tmp_path: Path) -> None:
    config = ControlPlaneConfig(database_path=tmp_path / "cp2.db")
    fresh = Database(config.database_path)
    fresh.initialize()
    with fresh.connect() as conn, conn:
        create_organization(conn, "Acme", org_id="org-acme")
        create_user(conn, "org-acme", "admin", user_id="user-admin")
        create_user(conn, "org-acme", "plain", user_id="user-plain")
        assign_role(conn, "user-admin", "builtin:org_admin")
        admin_token = issue_session(
            conn, "user-admin", idp="local", ttl_seconds=3600
        ).token
        plain_token = issue_session(
            conn, "user-plain", idp="local", ttl_seconds=3600
        ).token

    with TestClient(create_app(config)) as client:
        forbidden = client.post(
            "/admin/announcements", json={"title": "hi"},
            headers={"Authorization": f"Bearer {plain_token}"},
        )
        assert forbidden.status_code == 403

        empty = client.post(
            "/admin/announcements", json={"title": "  "},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert empty.status_code == 400

        sent = client.post(
            "/admin/announcements",
            json={"title": "维护公告", "detail": "今晚停机"},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert sent.status_code == 201
        assert sent.json() == {"sent": True, "recipients": 2}

        # Both users see it in their inbox.
        for token in (admin_token, plain_token):
            inbox = client.get(
                "/notifications", headers={"Authorization": f"Bearer {token}"}
            ).json()
            assert any(n["kind"] == "announcement" for n in inbox["notifications"])
            assert inbox["unread"] >= 1
