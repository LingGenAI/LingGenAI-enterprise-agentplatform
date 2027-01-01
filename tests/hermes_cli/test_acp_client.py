"""ACP client: live permission answers routed through the org policy (W18)."""

from __future__ import annotations

import json
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from hermes_cli.acp_client import AcpAgentSession, AcpError

STUB = Path(__file__).parent / "acp_stub_server.py"


class _PolicyStub(BaseHTTPRequestHandler):
    effects: dict[str, str] = {}

    def _respond(self, status: int, payload: dict) -> None:
        body = json.dumps({"detail": payload} if status >= 400 else payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # http.server naming
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode() or "{}")
        action = body.get("action", "")
        if action in self.effects:
            self._respond(
                200,
                {"effect": self.effects[action], "rule_id": None, "rule_name": None},
            )
        else:
            self._respond(403, {"error": "blocked", "rule_name": "deny-all"})

    def log_message(self, *_args) -> None:
        pass


@pytest.fixture
def policy_server():
    _PolicyStub.effects = {}
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _PolicyStub)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def _stub_argv(tmp_path: Path, log_name: str) -> tuple[list[str], Path]:
    log = tmp_path / log_name
    return [sys.executable, str(STUB)], log


def _run_turn(policy_url: str, log: Path, tmp_path: Path, token: str = "agt_x") -> dict:
    session = AcpAgentSession(
        [sys.executable, str(STUB)],
        control_plane_url=policy_url,
        agent_token=token,
        cwd=str(tmp_path),
    )
    import os

    os.environ["PERM_LOG"] = str(log)
    with session:
        init = session.initialize()
        assert init["agentInfo"]["name"] == "stub"
        session.new_session("hello")
        return session.send("do something")


def test_permission_allow_routes_to_allow_once(
    policy_server, tmp_path: Path, monkeypatch
) -> None:
    _PolicyStub.effects = {"tool.execute": "allow"}
    _argv, log = _stub_argv(tmp_path, "allow-log.jsonl")
    result = _run_turn(policy_server, log, tmp_path)
    assert result["text"] == "stub says ok"
    assert result["stopReason"] == "end_turn"
    answered = json.loads(log.read_text().strip())
    assert answered["optionId"] == "allow_once"


def test_permission_block_routes_to_deny(
    policy_server, tmp_path: Path, monkeypatch
) -> None:
    _PolicyStub.effects = {"tool.execute": "block"}
    _argv, log = _stub_argv(tmp_path, "deny-log.jsonl")
    result = _run_turn(policy_server, log, tmp_path)
    assert result["text"] == "stub says ok"
    answered = json.loads(log.read_text().strip())
    assert answered["optionId"] == "deny"


def test_permission_ask_without_approval_denies(
    policy_server, tmp_path: Path, monkeypatch
) -> None:
    _PolicyStub.effects = {"tool.execute": "ask"}
    _argv, log = _stub_argv(tmp_path, "ask-log.jsonl")
    _run_turn(policy_server, log, tmp_path)
    answered = json.loads(log.read_text().strip())
    assert answered["optionId"] == "deny"


def test_unreachable_policy_fails_closed(tmp_path: Path, monkeypatch) -> None:
    _argv, log = _stub_argv(tmp_path, "unreachable-log.jsonl")
    # A port nobody listens on: the gate must answer deny anyway.
    result = _run_turn("http://127.0.0.1:9", log, tmp_path)
    answered = json.loads(log.read_text().strip())
    assert answered["optionId"] == "deny"
    assert result["text"] == "stub says ok"


def test_no_credentials_answer_deny(tmp_path: Path, monkeypatch) -> None:
    _argv, log = _stub_argv(tmp_path, "nocreds-log.jsonl")
    session = AcpAgentSession(
        [sys.executable, str(STUB)],
        control_plane_url=None,
        agent_token=None,
        cwd=str(tmp_path),
    )
    import os

    os.environ["PERM_LOG"] = str(log)
    with session:
        session.initialize()
        session.new_session("hi")
        result = session.send("go")
    assert result["text"] == "stub says ok"
    answered = json.loads(log.read_text().strip())
    assert answered["optionId"] == "deny"


def test_permission_kind_maps_to_the_policy_action(
    policy_server, tmp_path: Path, monkeypatch
) -> None:
    import os

    _PolicyStub.effects = {"tool.edit": "allow"}  # NOT tool.execute
    log = tmp_path / "kind-log.jsonl"
    os.environ["PERM_LOG"] = str(log)
    os.environ["PERM_KIND"] = "edit"
    session = AcpAgentSession(
        [sys.executable, str(STUB)],
        control_plane_url=policy_server,
        agent_token="agt_x",
        cwd=str(tmp_path),
    )
    with session:
        session.initialize()
        session.new_session("hello")
        result = session.send("edit something")
    answered = json.loads(log.read_text().strip())
    assert answered["optionId"] == "allow_once"
    del result


def test_dead_agent_raises_acp_error(tmp_path: Path) -> None:
    # The agent exits immediately: stdout hits EOF and the session reports it.
    session = AcpAgentSession(
        [sys.executable, "-c", "raise SystemExit(0)"],
        cwd=str(tmp_path),
    )
    session.start()
    with pytest.raises(AcpError, match="closed the connection"):
        session.initialize()
    session.close()


def test_bad_executable_raises_acp_error(tmp_path: Path) -> None:
    fake = tmp_path / "not-an-agent"
    fake.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    session = AcpAgentSession([str(fake)], cwd=str(tmp_path))
    session.start()
    with pytest.raises(AcpError):
        session.initialize()
    session.close()
