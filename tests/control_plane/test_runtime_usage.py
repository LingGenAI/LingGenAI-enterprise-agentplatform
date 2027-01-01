"""Runtime usage reporting: estimated billing for gated CLI runs (W16)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.agent_tokens import issue_agent_token
from control_plane.agents import register_agent, transition_agent
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.reports import usage_report
from control_plane.sessions import issue_session


@pytest.fixture
def store(tmp_path: Path):
    db_path = tmp_path / "cp.db"
    database = Database(db_path)
    database.initialize()
    with database.connect() as conn, conn:
        org = create_organization(conn, "Acme", org_id="org-acme")
        create_user(conn, org, "owner", user_id="user-owner")
        create_user(conn, org, "peer", user_id="user-peer")
        create_user(conn, org, "admin", user_id="user-admin")
        assign_role(conn, "user-admin", "builtin:org_admin")
        register_agent(
            conn, org_id=org, name="Ops Bot", owner_id="user-owner", cost_center="ENG-42"
        )
        row = conn.execute("SELECT id FROM agents WHERE name = 'Ops Bot'").fetchone()
        for to_state, actor in (
            ("registered", "user-owner"),
            ("approved", "user-peer"),
            ("active", "user-owner"),
        ):
            transition_agent(conn, row[0], org_id=org, to_state=to_state, actor_id=actor)
    return database, db_path, "org-acme", row[0]


def test_runtime_usage_reports_estimated_rows_to_the_owner(store) -> None:
    _database, db_path, org, agent_id = store
    config = ControlPlaneConfig(database_path=db_path)
    with Database(db_path).connect() as conn, conn:
        token = issue_agent_token(
            conn, org_id=org, agent_id=agent_id, issued_by="user-owner"
        ).token
        admin = issue_session(conn, "user-admin", idp="local", ttl_seconds=3600).token

    with TestClient(create_app(config)) as client:
        # The machine channel only: sessions are not runtime tokens.
        via_session = client.post(
            "/agents/self/usage",
            json={"model": "claude-sonnet", "input_tokens": 100, "output_tokens": 50},
            headers={"Authorization": f"Bearer {admin}"},
        )
        assert via_session.status_code == 401

        ok = client.post(
            "/agents/self/usage",
            json={
                "model": "claude-sonnet",
                "input_tokens": 100,
                "output_tokens": 50,
                "request_id": "rt-1",
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["agent_id"] == agent_id

        # Idempotent retries never double-bill.
        again = client.post(
            "/agents/self/usage",
            json={
                "model": "claude-sonnet",
                "input_tokens": 100,
                "output_tokens": 50,
                "request_id": "rt-1",
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert again.status_code == 200

        # Validation guards.
        bad = client.post(
            "/agents/self/usage",
            json={"model": "m", "input_tokens": -1},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert bad.status_code == 400

        # Suspension kills the reporting channel with the token.
        client.post(
            f"/agents/{agent_id}/transition",
            json={"to_state": "suspended"},
            headers={"Authorization": f"Bearer {admin}"},
        )
        dead = client.post(
            "/agents/self/usage",
            json={"model": "m", "input_tokens": 1},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert dead.status_code == 401

    with Database(db_path).connect() as conn:
        rows = conn.execute(
            "SELECT user_id, agent_id, input_tokens, output_tokens, estimated, "
            "usage_source FROM usage_records"
        ).fetchall()
        assert len(rows) == 1  # the retry did not double-bill
        user, agent, tokens_in, tokens_out, estimated, source = rows[0]
        assert (user, agent) == ("user-owner", agent_id)
        assert (tokens_in, tokens_out) == (100, 50)
        assert estimated == 1
        assert source == "runtime"

        # The agent/cost_center report dimensions see CLI-side traffic.
        by_agent = usage_report(
            conn, scope="agent", start="2026-01-01", end="2030-12-31", org_id=org
        )
        assert [row.label for row in by_agent.rows] == ["Ops Bot"]
        assert by_agent.rows[0].input_tokens == 100
        by_center = usage_report(
            conn, scope="cost_center", start="2026-01-01", end="2030-12-31", org_id=org
        )
        assert [row.key for row in by_center.rows] == ["ENG-42"]


def test_policy_client_report_usage_roundtrip() -> None:
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from hermes_cli.policy_client import report_usage

    captured: list[tuple[str, str, dict]] = []

    class _Stub(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # http.server naming
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode() or "{}")
            captured.append(
                (self.path, self.headers.get("Authorization", ""), body)
            )
            payload = {"recorded": True, "agent_id": "agent_1"}.copy()
            raw = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_args) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        result = report_usage(
            base,
            "agt_x",
            {
                "model": "claude-sonnet",
                "input_tokens": 7,
                "output_tokens": 3,
                "request_id": "rt-2",
            },
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert result["recorded"] is True
    path, auth, body = captured[-1]
    assert path == "/agents/self/usage"
    assert auth == "Bearer agt_x"
    assert body == {
        "model": "claude-sonnet",
        "input_tokens": 7,
        "output_tokens": 3,
        "request_id": "rt-2",
    }
