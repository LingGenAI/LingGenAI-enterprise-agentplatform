"""Tests for ``hermes agents`` (Track A A0): local discovery + registration.

``discover`` scans the filesystem only (Hermes profiles + Claude Code / Codex /
OpenCode / WorkBuddy installs); ``register`` posts missing agents to the
control plane's ``/agents`` API by name (idempotent). No network in tests.
"""

from __future__ import annotations

import io
import json
import threading
import urllib.error
from argparse import ArgumentParser, Namespace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from hermes_cli import agents_cmd, control_plane_client
from hermes_cli.control_plane_client import ControlPlaneError
from hermes_cli.local_agents import LocalAgent, discover_local_agents
from hermes_cli.subcommands.agents import build_agents_parser


def _make_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    (home / ".hermes" / "profiles" / "coder").mkdir(parents=True)
    (home / ".hermes" / "config.yaml").write_text("model: {}\n", encoding="utf-8")
    (home / ".hermes" / "profiles" / ".deleted").mkdir()
    (home / ".claude").mkdir()
    (home / ".codex").mkdir()
    (home / ".config" / "opencode").mkdir(parents=True)
    (home / ".workbuddy").mkdir()
    return home


@pytest.fixture
def sample_agents() -> list[LocalAgent]:
    return [
        LocalAgent(
            kind="hermes",
            name="hermes-default",
            description="Hermes profile 'default'",
            blueprint={"kind": "hermes", "profile": "default", "home": "~/.hermes"},
        ),
        LocalAgent(
            kind="claude-code",
            name="claude-code",
            description="Claude Code installation",
            blueprint={"kind": "claude-code", "paths": ["~/.claude"]},
        ),
    ]


def _register_namespace(**overrides) -> Namespace:
    base = {
        "agents_action": "register",
        "control_plane": "https://cp.example",
        "token": "tok",
        "cost_center": "ENG-1",
        "risk_tier": "high",
        "dry_run": False,
        "json": True,
    }
    base.update(overrides)
    return Namespace(**base)


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def test_discovers_hermes_profiles_and_external_agents(tmp_path: Path) -> None:
    home = _make_home(tmp_path)
    agents = discover_local_agents(home=home, hermes_root=home / ".hermes")
    assert [agent.name for agent in agents] == [
        "hermes-default",
        "hermes-coder",
        "claude-code",
        "codex",
        "opencode",
        "workbuddy",
    ]
    coder = next(agent for agent in agents if agent.name == "hermes-coder")
    assert coder.blueprint == {
        "kind": "hermes",
        "profile": "coder",
        "home": "~/.hermes/profiles/coder",
    }
    claude = next(agent for agent in agents if agent.name == "claude-code")
    assert claude.blueprint == {"kind": "claude-code", "paths": ["~/.claude"]}
    assert str(tmp_path) not in json.dumps([agent.blueprint for agent in agents])


def test_discovers_nothing_in_an_empty_home(tmp_path: Path) -> None:
    home = tmp_path / "empty"
    home.mkdir()
    assert discover_local_agents(home=home, hermes_root=home / ".hermes") == []


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def test_discover_command_json_and_text(monkeypatch, capsys, sample_agents) -> None:
    monkeypatch.setattr(agents_cmd, "discover_local_agents", lambda: sample_agents)
    assert agents_cmd.agents_command(Namespace(agents_action="discover", json=True)) == 0
    payload = json.loads(capsys.readouterr().out)
    assert [item["name"] for item in payload] == ["hermes-default", "claude-code"]

    assert agents_cmd.agents_command(Namespace(agents_action="discover", json=False)) == 0
    out = capsys.readouterr().out
    assert "Discovered 2 local agent(s)" in out
    assert "hermes-default" in out


def test_unknown_subcommand_prints_usage(capsys) -> None:
    assert agents_cmd.agents_command(Namespace(agents_action=None)) == 2
    assert "usage: hermes agents" in capsys.readouterr().out


def test_register_requires_credentials(monkeypatch, capsys) -> None:
    monkeypatch.delenv(agents_cmd.ENV_URL, raising=False)
    monkeypatch.delenv(agents_cmd.ENV_TOKEN, raising=False)
    code = agents_cmd.agents_command(_register_namespace(control_plane=None, token=None))
    assert code == 2
    assert "Missing control plane credentials" in capsys.readouterr().err


def test_register_skips_existing_and_posts_missing(monkeypatch, capsys, sample_agents) -> None:
    monkeypatch.setattr(agents_cmd, "discover_local_agents", lambda: sample_agents)
    calls: list[tuple] = []

    def fake_list(url: str, token: str) -> list[dict]:
        return [{"name": "claude-code"}]

    def fake_register(url: str, token: str, payload: dict) -> dict:
        calls.append((url, token, payload))
        return {"id": "agent_new"}

    monkeypatch.setattr(agents_cmd, "list_agents", fake_list)
    monkeypatch.setattr(agents_cmd, "register_agent", fake_register)
    code = agents_cmd.agents_command(_register_namespace())
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {
        "registered": [{"name": "hermes-default", "id": "agent_new"}],
        "skipped": ["claude-code"],
        "would_register": [],
        "failed": [],
    }
    assert calls == [
        (
            "https://cp.example",
            "tok",
            {
                "name": "hermes-default",
                "description": "Hermes profile 'default'",
                "cost_center": "ENG-1",
                "risk_tier": "high",
                "blueprint": {"kind": "hermes", "profile": "default", "home": "~/.hermes"},
            },
        )
    ]


def test_register_uses_env_credentials_and_dry_run(monkeypatch, capsys, sample_agents) -> None:
    monkeypatch.setenv(agents_cmd.ENV_URL, "https://env.example/")
    monkeypatch.setenv(agents_cmd.ENV_TOKEN, "envtok")
    monkeypatch.setattr(agents_cmd, "discover_local_agents", lambda: sample_agents)
    seen: dict = {}

    def fake_list(url: str, token: str) -> list[dict]:
        seen["url"], seen["token"] = url, token
        return []

    posted: list[tuple] = []
    monkeypatch.setattr(agents_cmd, "list_agents", fake_list)
    monkeypatch.setattr(agents_cmd, "register_agent", lambda *args: posted.append(args))
    code = agents_cmd.agents_command(_register_namespace(control_plane=None, token=None, dry_run=True))
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["would_register"] == ["hermes-default", "claude-code"]
    assert out["registered"] == []
    assert posted == []
    assert (seen["url"], seen["token"]) == ("https://env.example", "envtok")


def test_register_reports_partial_failures(monkeypatch, capsys, sample_agents) -> None:
    monkeypatch.setattr(agents_cmd, "discover_local_agents", lambda: sample_agents)
    monkeypatch.setattr(agents_cmd, "list_agents", lambda url, token: [])

    def fake_register(url: str, token: str, payload: dict) -> dict:
        if payload["name"] == "claude-code":
            raise ControlPlaneError("agents.manage is required", status=403)
        return {"id": "agent_ok"}

    monkeypatch.setattr(agents_cmd, "register_agent", fake_register)
    assert agents_cmd.agents_command(_register_namespace()) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["registered"] == [{"name": "hermes-default", "id": "agent_ok"}]
    assert out["failed"] == [{"name": "claude-code", "error": "agents.manage is required"}]


def test_register_returns_1_when_roster_cannot_be_read(monkeypatch, capsys, sample_agents) -> None:
    monkeypatch.setattr(agents_cmd, "discover_local_agents", lambda: sample_agents)

    def failed_list(url: str, token: str) -> list[dict]:
        raise ControlPlaneError("control plane unreachable: refused")

    monkeypatch.setattr(agents_cmd, "list_agents", failed_list)
    assert agents_cmd.agents_command(_register_namespace()) == 1
    assert "control plane unreachable" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Control-plane client
# ---------------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, body: dict) -> None:
        self._body = json.dumps(body).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc) -> bool:
        return False


def test_client_shapes_request(monkeypatch) -> None:
    captured: dict = {}

    def fake_urlopen(request, timeout=None):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["auth"] = request.get_header("Authorization")
        captured["timeout"] = timeout
        return _FakeResponse({"agents": [{"name": "a"}]})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    assert control_plane_client.list_agents("https://cp.example/", "tok") == [{"name": "a"}]
    assert captured == {
        "url": "https://cp.example/agents",
        "method": "GET",
        "auth": "Bearer tok",
        "timeout": control_plane_client.DEFAULT_TIMEOUT_S,
    }


def test_client_maps_http_error_detail(monkeypatch) -> None:
    def fake_urlopen(request, timeout=None):
        body = json.dumps({"detail": "agents.manage is required"}).encode("utf-8")
        raise urllib.error.HTTPError(
            request.full_url, 403, "Forbidden", {}, io.BytesIO(body)
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(ControlPlaneError) as excinfo:
        control_plane_client.list_agents("https://cp.example", "tok")
    assert excinfo.value.status == 403
    assert str(excinfo.value) == "agents.manage is required"


def test_client_maps_transport_failure(monkeypatch) -> None:
    def fake_urlopen(request, timeout=None):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(ControlPlaneError) as excinfo:
        control_plane_client.register_agent("https://cp.example", "tok", {"name": "x"})
    assert "unreachable" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def test_parser_attaches_subcommands() -> None:
    parser = ArgumentParser()
    subparsers = parser.add_subparsers(dest="command")
    build_agents_parser(subparsers)
    args = parser.parse_args(
        [
            "agents",
            "register",
            "--dry-run",
            "--control-plane",
            "https://cp.example",
            "--risk-tier",
            "high",
            "--json",
        ]
    )
    assert args.command == "agents"
    assert args.agents_action == "register"
    assert args.control_plane == "https://cp.example"
    assert args.risk_tier == "high"
    assert args.dry_run is True
    assert args.json is True
    discover = parser.parse_args(["agents", "discover", "--json"])
    assert discover.agents_action == "discover"
    assert discover.json is True


# ---------------------------------------------------------------------------
# Real-HTTP round trip against a loopback stub (same wire as registry_api.py)
# ---------------------------------------------------------------------------


@pytest.fixture
def control_plane_stub():
    state = {"agents": [], "posts": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep test output quiet
            return

        def _send(self, code: int, payload: dict) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path != "/agents":
                return self._send(404, {"detail": "Not Found"})
            return self._send(200, {"agents": state["agents"]})

        def do_POST(self):
            if self.path != "/agents":
                return self._send(404, {"detail": "Not Found"})
            if self.headers.get("Authorization") != "Bearer admin-token":
                return self._send(403, {"detail": "agents.manage is required"})
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            created = {
                "id": f"agent_{len(state['agents']) + 1}",
                "lifecycle_state": "draft",
                **payload,
            }
            state["agents"].append(created)
            state["posts"] += 1
            return self._send(201, created)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_register_round_trip_against_http_control_plane(
    monkeypatch, capsys, sample_agents, control_plane_stub
) -> None:
    url, state = control_plane_stub
    monkeypatch.setattr(agents_cmd, "discover_local_agents", lambda: sample_agents)
    namespace = _register_namespace(control_plane=url, token="admin-token", cost_center="")
    assert agents_cmd.agents_command(namespace) == 0
    first = json.loads(capsys.readouterr().out)
    assert [item["name"] for item in first["registered"]] == ["hermes-default", "claude-code"]
    assert state["posts"] == 2
    assert state["agents"][0]["name"] == "hermes-default"
    assert state["agents"][0]["blueprint"] == sample_agents[0].blueprint
    assert state["agents"][0]["risk_tier"] == "high"

    # Idempotent: the second run skips everything already on the roster.
    assert agents_cmd.agents_command(namespace) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["registered"] == []
    assert second["skipped"] == ["hermes-default", "claude-code"]
    assert state["posts"] == 2


def test_register_surfaces_403_detail_from_the_wire(
    monkeypatch, capsys, sample_agents, control_plane_stub
) -> None:
    url, state = control_plane_stub
    monkeypatch.setattr(agents_cmd, "discover_local_agents", lambda: sample_agents)
    namespace = _register_namespace(control_plane=url, token="read-only-token")
    assert agents_cmd.agents_command(namespace) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["registered"] == []
    assert [item["name"] for item in out["failed"]] == ["hermes-default", "claude-code"]
    assert all("agents.manage is required" in item["error"] for item in out["failed"])
    assert state["posts"] == 0
