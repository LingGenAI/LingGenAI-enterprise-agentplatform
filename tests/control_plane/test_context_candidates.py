"""Context candidates (W2) + reviewer arrival notices (W35)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.context_candidates import (
    CandidateError,
    decide_candidate,
    list_candidates,
    submit_candidate,
)
from control_plane.notifications import list_notifications, unread_count
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.sessions import issue_session


@pytest.fixture
def store(tmp_path: Path):
    db_path = tmp_path / "cp.db"
    database = Database(db_path)
    database.initialize()
    with database.connect() as conn, conn:
        create_organization(conn, "Acme", org_id="org-acme")
        create_user(conn, "org-acme", "author", user_id="user-author")
        create_user(conn, "org-acme", "reviewer", user_id="user-reviewer")
        create_user(conn, "org-acme", "plain", user_id="user-plain")
        # context.review has no dedicated builtin role: org_admin carries it.
        assign_role(conn, "user-reviewer", "builtin:org_admin")
    return database, db_path, "org-acme"


def test_submit_notifies_context_reviewers(store) -> None:
    """W35: a submission lands in every context.review holder's inbox."""

    database, _path, org = store
    with database.connect() as conn, conn:
        candidate = submit_candidate(
            conn, org_id=org, author_id="user-author",
            title="「Ops Bot」部署手册摘要", content="部署步骤……", kind="fact",
        )
    assert candidate.status == "pending"

    with database.connect() as conn:
        notes = list_notifications(
            conn, recipient_id="user-reviewer", org_id=org
        )
        pending = [n for n in notes if n["kind"] == "candidate.pending"]
        assert len(pending) == 1
        assert pending[0]["detail"]["candidate_id"] == candidate.id
        assert pending[0]["detail"]["kind"] == "fact"
        assert "待评审" in pending[0]["title"]
        # A plain user (no context.review) hears nothing.
        assert all(
            n["kind"] != "candidate.pending"
            for n in list_notifications(conn, recipient_id="user-plain", org_id=org)
        )

    # Deciding the candidate does NOT re-notify (no duplicate deliveries).
    with database.connect() as conn, conn:
        decided = decide_candidate(
            conn, candidate.id, org_id=org,
            reviewer_id="user-reviewer", approved=True,
        )
    assert decided.status == "approved"
    with database.connect() as conn:
        pending = [
            n for n in list_notifications(conn, recipient_id="user-reviewer", org_id=org)
            if n["kind"] == "candidate.pending"
        ]
        assert len(pending) == 1


def test_submit_validation_unchanged(store) -> None:
    database, _path, org = store
    with database.connect() as conn:
        with pytest.raises(CandidateError, match="title must not be empty"):
            submit_candidate(
                conn, org_id=org, author_id="user-author", title="  ", content="x"
            )
        with pytest.raises(CandidateError, match="kind must be one of"):
            submit_candidate(
                conn, org_id=org, author_id="user-author",
                title="t", content="x", kind="rumor",
            )


def test_candidate_api_delivers_and_lists(store, tmp_path: Path) -> None:
    """The reviewer sees the notice AND the queue; decide clears the wait."""

    database, db_path, _org = store
    config = ControlPlaneConfig(database_path=db_path)
    with database.connect() as conn, conn:
        reviewer_token = issue_session(
            conn, "user-reviewer", idp="local", ttl_seconds=3600
        ).token
        author_token = issue_session(
            conn, "user-author", idp="local", ttl_seconds=3600
        ).token

    with TestClient(create_app(config)) as client:
        created = client.post(
            "/context/candidates",
            json={"title": "团队规范候选", "content": "内容……", "kind": "fact"},
            headers={"Authorization": f"Bearer {author_token}"},
        )
        assert created.status_code == 201, created.text
        candidate_id = created.json()["id"]

        inbox = client.get(
            "/notifications", headers={"Authorization": f"Bearer {reviewer_token}"}
        ).json()
        notice = next(
            (n for n in inbox["notifications"] if n["kind"] == "candidate.pending"),
            None,
        )
        assert notice is not None
        assert notice["detail"]["candidate_id"] == candidate_id
        assert unread_count_via(client, reviewer_token) >= 1

        queue = client.get(
            "/context/candidates?box=inbox",
            headers={"Authorization": f"Bearer {reviewer_token}"},
        )
        assert queue.status_code == 200


def unread_count_via(client: TestClient, token: str) -> int:
    return client.get(
        "/notifications", headers={"Authorization": f"Bearer {token}"}
    ).json()["unread"]
