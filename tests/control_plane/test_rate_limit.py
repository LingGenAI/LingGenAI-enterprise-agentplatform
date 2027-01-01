"""Rate limiting for credential issuance endpoints (W36)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.rate_limit import ISSUE_RATE_LIMIT, allow, reset
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session

API_KEY = "issue-key:user-alice"
TOKEN_KEY = "issue-token:user-admin"


def test_allow_slides_the_window_and_isolates_keys() -> None:
    reset()
    t0 = 1000.0
    # The limit fills exactly.
    for i in range(ISSUE_RATE_LIMIT):
        assert allow(API_KEY, now=t0 + i)
    assert not allow(API_KEY, now=t0 + ISSUE_RATE_LIMIT)  # over

    # Another actor is a different window entirely.
    assert allow("issue-key:user-bob", now=t0 + ISSUE_RATE_LIMIT)

    # Sliding: one full window later the old hits have drained away —
    # at t0+61 the cutoff is t0+1, so 9 of 10 remain and exactly one more
    # burst of two fits before the window refuses again.
    assert allow(API_KEY, now=t0 + 61.0)
    assert allow(API_KEY, now=t0 + 61.0)
    assert not allow(API_KEY, now=t0 + 61.0)

    # Endpoint prefixes keep quotas from bleeding across surfaces.
    assert allow(TOKEN_KEY, now=t0)
    reset()


def test_key_issuance_is_capped_at_ten_per_minute(
    tmp_path: Path,
) -> None:
    reset()
    fresh = Database(tmp_path / "cp.db")
    fresh.initialize()
    with fresh.connect() as conn, conn:
        create_organization(conn, "Acme", org_id="org-acme")
        create_user(conn, "org-acme", "alice", user_id="user-alice")
        session = issue_session(
            conn, "user-alice", idp="local", ttl_seconds=3600
        ).token

    with TestClient(create_app(ControlPlaneConfig(database_path=tmp_path / "cp.db"))) as client:
        statuses = []
        for _ in range(ISSUE_RATE_LIMIT + 1):
            response = client.post(
                "/auth/keys", json={"name": "burst"},
                headers={"Authorization": f"Bearer {session}"},
            )
            statuses.append(response.status_code)
        assert statuses[:ISSUE_RATE_LIMIT] == [201] * ISSUE_RATE_LIMIT
        assert statuses[-1] == 429
        assert "retry" in response.json()["detail"]

        # Reads are NOT throttled — only issuance.
        listing = client.get("/auth/keys", headers={"Authorization": f"Bearer {session}"})
        assert listing.status_code == 200
        assert len(listing.json()["keys"]) == ISSUE_RATE_LIMIT
    reset()


def test_agent_token_issuance_shares_the_guard(tmp_path: Path) -> None:
    reset()
    fresh = Database(tmp_path / "cp2.db")
    fresh.initialize()
    with fresh.connect() as conn, conn:
        create_organization(conn, "Acme", org_id="org-acme")
        create_user(conn, "org-acme", "admin", user_id="user-admin")
        assign_role(conn, "user-admin", "builtin:org_admin")
        session = issue_session(
            conn, "user-admin", idp="local", ttl_seconds=3600
        ).token
        conn.execute(
            "INSERT INTO agents (id, org_id, name, owner_id, lifecycle_state) "
            "VALUES ('agent_1', 'org-acme', 'Bot', 'user-admin', 'active')"
        )

    with TestClient(create_app(ControlPlaneConfig(database_path=tmp_path / "cp2.db"))) as client:
        statuses = [
            client.post(
                "/agents/agent_1/tokens", json={},
                headers={"Authorization": f"Bearer {session}"},
            ).status_code
            for _ in range(ISSUE_RATE_LIMIT + 1)
        ]
        assert statuses[:ISSUE_RATE_LIMIT] == [201] * ISSUE_RATE_LIMIT
        assert statuses[-1] == 429
    reset()


@pytest.fixture(autouse=True)
def _clean_windows():
    reset()
    yield
    reset()
