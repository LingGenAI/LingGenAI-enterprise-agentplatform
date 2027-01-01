"""agent_runtime: policy gating, argv translation, fake-CLI execution (W15)."""

from __future__ import annotations

import json
import stat
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from hermes_cli.agent_runtime import (
    GateError,
    build_claude_argv,
    build_hermes_argv,
    gate_tools,
    run_claude,
    run_hermes,
)


class _GateStub(BaseHTTPRequestHandler):
    """Enforce responses keyed by the action inside the request body."""

    effects: dict[str, str] = {}
    locked: list[str] | None = None  # W20: the org's locked toolset (GET)
    max_mode: str | None = None  # W29: the org's runtime-mode ceiling (GET)
    seen_actions: list[str] = []

    def _respond(self, status: int, payload: dict) -> None:
        body = json.dumps({"detail": payload} if status >= 400 else payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # http.server naming
        if self.path == "/agents/self/locked-tools":
            if _GateStub.locked is None and _GateStub.max_mode is None:
                self._respond(404, {"error": "no runtime constraints"})
            else:
                self._respond(200, {
                    "locked_tools": _GateStub.locked or [],
                    "max_runtime_mode": _GateStub.max_mode or "",
                })
        else:
            self._respond(404, {"error": "no locked toolset"})

    def do_POST(self) -> None:  # http.server naming
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode() or "{}")
        action = body.get("action", "")
        _GateStub.seen_actions.append(action)
        if action in self.effects:
            self._respond(200, {"effect": self.effects[action], "rule_id": None, "rule_name": None})
        else:
            self._respond(403, {"error": "action blocked by policy", "rule_name": "deny-all"})

    def log_message(self, *_args) -> None:
        pass


@pytest.fixture
def gate_server():
    _GateStub.effects = {"tool.Read": "allow", "tool.Grep": "allow"}
    _GateStub.locked = None
    _GateStub.max_mode = None
    _GateStub.seen_actions = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _GateStub)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_gate_tools_classifies_allow_ask_and_block(gate_server) -> None:
    _GateStub.effects = {
        "tool.Read": "allow",
        "tool.Edit": "ask",     # unapproved ask never passes
        "tool.Bash": "block",
    }
    decision = gate_tools(gate_server, "agt_x", ["Read", "Edit", "Bash"])
    assert decision.allowed == ["Read"]
    assert decision.denied == ["Edit", "Bash"]
    assert not decision.refused


def test_gate_tools_fails_closed_when_unreachable() -> None:
    with pytest.raises(GateError, match="policy gate unreachable"):
        gate_tools("http://127.0.0.1:9", "agt_x", ["Read"])


def test_gate_tools_refused_when_nothing_survives(gate_server) -> None:
    _GateStub.effects = {}  # every action gets the structured 403
    decision = gate_tools(gate_server, "agt_x", ["Bash", "Edit"])
    assert decision.refused
    assert decision.allowed == []


def test_build_claude_argv_translates_the_gate() -> None:
    argv = build_claude_argv(
        "say hi", model="sonnet", allowed=["Read", "Grep"], denied=["Bash"]
    )
    assert argv[:4] == ["claude", "-p", "--output-format", "json"]
    assert argv[4:6] == ["--model", "sonnet"]
    # --allowedTools consumes the allowed list as space-separated values.
    assert argv[6] == "--allowedTools"
    assert argv[7:9] == ["Read", "Grep"]
    assert argv[9] == "--disallowedTools"
    assert argv[10] == "Bash"
    assert argv[-1] == "say hi"


def test_run_claude_executes_the_fake_binary(tmp_path: Path, monkeypatch) -> None:
    import sys

    fake = tmp_path / "claude"
    captured = tmp_path / "argv.json"
    fake.write_text(
        "#!/bin/sh\n"
        f"{sys.executable} -c 'import json, sys; print(json.dumps(sys.argv[1:]))' "
        '"$@" > "$CAPTURE"\n'
        'printf \'{"result":"done","total_cost_usd":0.0123,"num_turns":2,'
        '"is_error":false,"model":"claude-sonnet",'
        '"usage":{"input_tokens":120,"output_tokens":30}}\'\n',
        encoding="utf-8",
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("CAPTURE", str(captured))
    monkeypatch.chdir(tmp_path)

    result = run_claude(
        "deploy the thing", allowed=["Read"], denied=["Bash"], timeout_s=30
    )
    assert result.text == "done"
    assert result.cost_usd == pytest.approx(0.0123)
    assert result.num_turns == 2
    assert result.is_error is False
    # W16: usage + model are parsed for estimated billing.
    assert result.model == "claude-sonnet"
    assert result.input_tokens == 120
    assert result.output_tokens == 30
    assert result.usage_payload == {
        "model": "claude-sonnet",
        "input_tokens": 120,
        "output_tokens": 30,
        "requests": 2,
    }

    argv = json.loads(captured.read_text())  # script args: no "claude" prefix
    assert argv[:3] == ["-p", "--output-format", "json"]
    assert "--allowedTools" in argv and "Read" in argv
    assert "--disallowedTools" in argv and "Bash" in argv
    assert argv[-1] == "deploy the thing"


def test_run_result_usage_payload_absent_without_usage(tmp_path: Path, monkeypatch) -> None:
    fake = tmp_path / "claude"
    fake.write_text(
        '#!/bin/sh\nprintf \'{"result":"no usage here","is_error":false}\'\n',
        encoding="utf-8",
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    result = run_claude("x", timeout_s=30)
    assert result.usage_payload is None
    assert result.model is None


def test_build_hermes_argv_whitelist_and_usage_file() -> None:
    argv = build_hermes_argv(
        "summarize the week",
        model="anthropic/claude-sonnet-4.6",
        allowed=["safe", "web"],
        usage_file="/tmp/u.json",
    )
    # -z carries the prompt; -t is a comma-separated whitelist; usage goes to a file.
    assert argv[:3] == ["hermes", "-z", "summarize the week"]
    assert argv[3:5] == ["-m", "anthropic/claude-sonnet-4.6"]
    assert argv[5:7] == ["-t", "safe,web"]
    assert argv[7:9] == ["--usage-file", "/tmp/u.json"]
    # A denied toolset simply never appears (whitelist semantics).
    bare = build_hermes_argv("x", allowed=["safe"])
    assert "-t" in bare and "web" not in bare[bare.index("-t") + 1]


def test_run_hermes_reads_the_usage_report(tmp_path: Path, monkeypatch) -> None:
    import sys

    usage_dir = tmp_path / "usage"
    usage_dir.mkdir()
    fake = tmp_path / "hermes"
    fake.write_text(
        "#!/bin/sh\n"
        # Echo the argv so the test can assert the translation, then write
        # the usage report wherever --usage-file points.
        f"{sys.executable} -c 'import json, sys; print(json.dumps(sys.argv[1:]))' "
        '"$@" > "$ARGV_OUT"\n'
        'printf "hermes says hi"\n'
        'printf \'{"estimated_cost_usd":0.021,"input_tokens":80,"output_tokens":20,'
        '"api_calls":2,"model":"moma/glm-5.3","failed":false}\' > "$USAGE_OUT"\n',
        encoding="utf-8",
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("ARGV_OUT", str(tmp_path / "argv.json"))
    monkeypatch.setenv("USAGE_OUT", str(usage_dir / "usage-report.json"))
    monkeypatch.chdir(tmp_path)

    result = run_hermes(
        "do the thing", model="moma/glm-5.3", allowed=["safe"], usage_dir=str(usage_dir), timeout_s=30
    )
    assert result.text == "hermes says hi"
    assert result.cost_usd == pytest.approx(0.021)
    assert result.model == "moma/glm-5.3"
    assert result.input_tokens == 80
    assert result.output_tokens == 20
    assert result.num_turns == 2  # api_calls
    assert result.usage_payload == {
        "model": "moma/glm-5.3",
        "input_tokens": 80,
        "output_tokens": 20,
        "requests": 2,
    }
    argv = json.loads((tmp_path / "argv.json").read_text())  # no "hermes" prefix
    assert argv[:2] == ["-z", "do the thing"]
    assert "-t" in argv and argv[argv.index("-t") + 1] == "safe"
    assert "--usage-file" in argv


def test_run_hermes_reports_missing_usage_report_as_absent(
    tmp_path: Path, monkeypatch
) -> None:
    fake = tmp_path / "hermes"
    fake.write_text('#!/bin/sh\nprintf "plain"\n', encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    result = run_hermes("x", allowed=None, usage_dir=str(tmp_path), timeout_s=30)
    assert result.text == "plain"
    assert result.usage_payload is None
    assert result.model is None


def test_run_claude_reports_nonzero_exit(tmp_path: Path, monkeypatch) -> None:
    fake = tmp_path / "claude"
    fake.write_text("#!/bin/sh\necho boom >&2\nexit 2\n", encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    with pytest.raises(GateError, match="exited 2"):
        run_claude("x", timeout_s=30)


def test_run_claude_rejects_non_json_stdout(tmp_path: Path, monkeypatch) -> None:
    fake = tmp_path / "claude"
    fake.write_text("#!/bin/sh\necho not-json\n", encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    with pytest.raises(GateError, match="non-JSON"):
        run_claude("x", timeout_s=30)


def test_run_command_local_mode_without_credentials(tmp_path, monkeypatch) -> None:
    """No URL/token → local mode: ungated, note printed, exit 0."""

    fake = tmp_path / "claude"
    fake.write_text(
        '#!/bin/sh\nprintf \'{"result":"local ok","is_error":false}\'\n',
        encoding="utf-8",
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EAP_CONTROL_PLANE_URL", raising=False)
    monkeypatch.delenv("EAP_AGENT_TOKEN", raising=False)

    from types import SimpleNamespace

    from hermes_cli.agents_cmd import _run_command

    rc = _run_command(
        SimpleNamespace(
            agents_action="run",
            prompt="hi",
            model="",
            tools=None,
            control_plane="",
            agent_token="",
            json=False,
        )
    )
    assert rc == 0


def test_run_command_org_lock_narrows_candidates(
    gate_server, tmp_path, monkeypatch, capsys
) -> None:
    """W20: the org lock wins over the user's tool request — the lock-external
    candidate (Bash) never even reaches the policy gate."""

    _GateStub.locked = ["Read"]  # the org locked only Read
    _GateStub.seen_actions = []
    fake = tmp_path / "claude"
    fake.write_text(
        '#!/bin/sh\nprintf \'{"result":"gated ok","is_error":false}\'\n',
        encoding="utf-8",
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EAP_CONTROL_PLANE_URL", raising=False)
    monkeypatch.delenv("EAP_AGENT_TOKEN", raising=False)

    from types import SimpleNamespace

    from hermes_cli.agents_cmd import _run_command

    rc = _run_command(
        SimpleNamespace(
            agents_action="run",
            prompt="hi",
            model="",
            tools=["Read", "Bash"],
            control_plane=gate_server,
            agent_token="agt_x",
            json=False,
        )
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "candidates narrowed to 1 of 2" in out
    assert _GateStub.seen_actions == ["tool.Read"]  # Bash dropped pre-gate


def test_run_command_org_lock_empty_intersection_refuses(
    gate_server, capsys
) -> None:
    """W20: locked and requested tools with nothing in common refuse the run
    before any agent process or enforce call."""

    _GateStub.locked = ["WebFetch"]
    _GateStub.seen_actions = []

    from types import SimpleNamespace

    from hermes_cli.agents_cmd import _run_command

    rc = _run_command(
        SimpleNamespace(
            agents_action="run",
            prompt="hi",
            model="",
            tools=["Read", "Bash"],
            control_plane=gate_server,
            agent_token="agt_x",
            json=False,
        )
    )
    assert rc == 1
    err = capsys.readouterr().err
    assert "no intersection" in err
    assert _GateStub.seen_actions == []  # the gate was never consulted


def test_build_opencode_argv_is_evidence_only() -> None:
    """W28: the argv carries exactly the flags the binary itself proves —
    `run`, the prompt, nothing else (no guessed --json)."""

    from hermes_cli.agent_runtime import build_opencode_argv

    assert build_opencode_argv("hello world") == ["opencode", "run", "hello world"]


def test_build_claude_argv_carries_the_permission_mode() -> None:
    """W29: the mode rides the evidence-backed --permission-mode flag."""

    from hermes_cli.agent_runtime import build_claude_argv

    argv = build_claude_argv("hi", allowed=["Read"], permission_mode="default")
    assert "--permission-mode" in argv
    assert argv[argv.index("--permission-mode") + 1] == "default"
    bare = build_claude_argv("hi")
    assert "--permission-mode" not in bare


def test_clamp_runtime_mode_never_widens() -> None:
    """W29: a mode above the ceiling drops to it; below/at passes; unknown
    modes and no ceiling pass through untouched."""

    from hermes_cli.agent_runtime import clamp_runtime_mode

    assert clamp_runtime_mode("bypassPermissions", "default") == "default"
    assert clamp_runtime_mode("bypassPermissions", "acceptEdits") == "acceptEdits"
    assert clamp_runtime_mode("acceptEdits", "acceptEdits") == "acceptEdits"
    assert clamp_runtime_mode("default", "bypassPermissions") == "default"
    assert clamp_runtime_mode("bypassPermissions", None) == "bypassPermissions"
    assert clamp_runtime_mode("plan", "default") == "plan"  # unknown vocabulary passes


def test_run_command_clamps_mode_to_org_ceiling(
    gate_server, tmp_path, monkeypatch, capsys
) -> None:
    """W29: `--mode bypassPermissions` under a default ceiling runs claude
    with `--permission-mode default` on its argv."""

    _GateStub.max_mode = "default"
    fake = tmp_path / "claude"
    fake.write_text(
        '#!/bin/sh\ncase " $* " in *"--permission-mode"*) printf \'{"result":"m","is_error":false}\' ;;'
        ' *) printf \'{"result":"no-mode","is_error":false}\' ;; esac\n',
        encoding="utf-8",
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EAP_CONTROL_PLANE_URL", raising=False)
    monkeypatch.delenv("EAP_AGENT_TOKEN", raising=False)

    from types import SimpleNamespace

    from hermes_cli.agents_cmd import _run_command

    rc = _run_command(
        SimpleNamespace(
            agents_action="run",
            prompt="hi",
            model="",
            tools=None,
            control_plane=gate_server,
            agent_token="agt_x",
            json=False,
            mode="bypassPermissions",
        )
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "clamped to default" in out
    assert out.strip().endswith("m")  # the argv-matched stub branch ran


def test_run_opencode_text_level_success(tmp_path, monkeypatch) -> None:
    """W28: a plain-text stdout becomes the result; no usage is reported."""

    fake = tmp_path / "opencode"
    fake.write_text(
        '#!/bin/sh\nprintf "plain answer\\n"\n', encoding="utf-8"
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    from hermes_cli.agent_runtime import run_opencode

    result = run_opencode("hi", cwd=str(tmp_path))
    assert result.text == "plain answer"
    assert result.usage_payload is None  # no structured usage → no report
    assert result.is_error is False


def test_run_opencode_nonzero_exit_refuses(tmp_path, monkeypatch) -> None:
    fake = tmp_path / "opencode"
    fake.write_text('#!/bin/sh\necho "boom" >&2\nexit 3\n', encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    import pytest

    from hermes_cli.agent_runtime import GateError, run_opencode

    with pytest.raises(GateError, match="exited 3"):
        run_opencode("hi", cwd=str(tmp_path))


def test_run_command_opencode_whole_run_admission(
    gate_server, tmp_path, monkeypatch, capsys
) -> None:
    """W28: `--agent opencode` gates (whole-run admission) then runs the
    binary and prints its text — no usage reporting happens."""

    _GateStub.seen_actions = []
    fake = tmp_path / "opencode"
    fake.write_text('#!/bin/sh\nprintf "opencode says hi\\n"\n', encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EAP_CONTROL_PLANE_URL", raising=False)
    monkeypatch.delenv("EAP_AGENT_TOKEN", raising=False)

    from types import SimpleNamespace

    from hermes_cli.agents_cmd import _run_command

    rc = _run_command(
        SimpleNamespace(
            agents_action="run",
            prompt="hi",
            model="",
            tools=None,
            control_plane=gate_server,
            agent_token="agt_x",
            json=False,
            agent="opencode",
        )
    )
    assert rc == 0
    captured = capsys.readouterr()
    assert "opencode says hi" in captured.out
    assert "Policy gate: 2 allowed" in captured.out
    # The gate consulted the standard candidates (Read/Grep allow).
    assert "tool.Read" in _GateStub.seen_actions
    assert "usage reported" not in captured.err  # text-level: no report
