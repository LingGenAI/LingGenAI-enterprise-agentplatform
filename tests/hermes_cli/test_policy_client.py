"""hermes_cli.policy_client: request shapes and loopback round-trips (W12)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from hermes_cli.control_plane_client import ControlPlaneError
from hermes_cli.policy_client import evaluate, enforce, heartbeat


class _Stub(BaseHTTPRequestHandler):
    calls: list[tuple[str, str, dict | None]] = []

    def _respond(self, status: int, payload: dict | str) -> None:
        body = json.dumps({"detail": payload} if status >= 400 else payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # http.server naming
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8") if length else ""
        body = json.loads(raw) if raw else None
        _Stub.calls.append((self.path, self.headers.get("Authorization", ""), body))
        if self.path == "/policy/evaluate":
            self._respond(200, {"effect": "block", "rule_id": None, "rule_name": None})
        elif self.path == "/policy/enforce" and body and body.get("action") == "tool.write":
            # A structured enforcement refusal (dict detail).
            self._respond(
                403,
                {
                    "error": "action blocked by policy",
                    "effect": "block",
                    "rule_name": "no-write",
                },
            )
        elif self.path == "/policy/enforce":
            self._respond(200, {"effect": "allow", "rule_name": "all"})
        elif self.path == "/agents/self/heartbeat":
            self._respond(
                200,
                {
                    "agent_id": "agent_1",
                    "lifecycle_state": "active",
                    "last_seen_at": "2026-12-29T12:00:00+00:00",
                    "runtime_capabilities": body.get("capabilities") if body else None,
                },
            )
        else:
            self._respond(404, "not found")

    def log_message(self, *_args) -> None:
        pass


@pytest.fixture
def server():
    _Stub.calls = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_evaluate_sends_the_probe_shape(server) -> None:
    result = evaluate(server, "agt_x", "tool.read", resource="repo:acme")
    assert result["effect"] == "block"
    path, auth, body = _Stub.calls[-1]
    assert path == "/policy/evaluate"
    assert auth == "Bearer agt_x"
    assert body == {"agent_id": None, "action": "tool.read", "resource": "repo:acme"}


def test_enforce_flattens_the_structured_refusal(server) -> None:
    result = enforce(server, "agt_x", "tool.read")
    assert result["effect"] == "allow"

    with pytest.raises(ControlPlaneError) as excinfo:
        enforce(server, "agt_x", "tool.write", payload={"n": 1})
    message = str(excinfo.value)
    assert "action blocked by policy" in message
    assert "no-write" in message
    assert excinfo.value.status == 403
    path, _auth, body = _Stub.calls[-1]
    assert path == "/policy/enforce"
    assert body == {"action": "tool.write", "payload": {"n": 1}}


def test_heartbeat_reports_capabilities(server) -> None:
    result = heartbeat(server, "agt_x", capabilities={"models": ["gpt-x"]})
    assert result["agent_id"] == "agent_1"
    assert result["runtime_capabilities"] == {"models": ["gpt-x"]}
    path, auth, body = _Stub.calls[-1]
    assert path == "/agents/self/heartbeat"
    assert auth == "Bearer agt_x"
    assert body == {"capabilities": {"models": ["gpt-x"]}}

    bare = heartbeat(server, "agt_x")
    path, _auth, body = _Stub.calls[-1]
    assert body == {}
    assert bare["runtime_capabilities"] is None
