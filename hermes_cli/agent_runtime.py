"""Enterprise-gated runtime for external CLI agents (A3-1 v1, W15).

Reality check first: the CLIs on this host expose no JSON-RPC ACP surface —
Claude Code's programmatic interface is `claude -p --output-format=json`
with PRE-AUTHORIZATION flags (`--allowedTools` / `--disallowedTools`), and
permission prompts have no interactive answer channel in print mode. So the
EAP control model here is *gate before launch*: translate org policy into
the CLI's own tool-authorization flags, run, and report.

Gating semantics (fail-closed throughout):

- ``allow``   → tool goes into ``--allowedTools``;
- ``ask``/``block`` → tool is denied (an unapproved ``ask`` never passes);
- credentials present but the control plane is unreachable → the run is
  REFUSED (a broken gate never forwards);
- no credentials at all → local mode: run ungated, with an explicit note.
"""

from __future__ import annotations

import json
import subprocess

from .control_plane_client import ControlPlaneError
from .policy_client import evaluate

#: Tools the gate considers when the caller does not name any.
DEFAULT_TOOL_CANDIDATES = (
    "Bash",
    "Edit",
    "Read",
    "Write",
    "Grep",
    "Glob",
    "WebFetch",
    "WebSearch",
)

#: Hermes toolsets the gate considers for `--agent hermes` (`-t` is a
#: whitelist: a toolset not on the flag is not enabled).
HERMES_TOOLSET_CANDIDATES = ("safe", "web", "vision", "debugging")

#: Claude permission-mode ladder (W29) — mirrors control_plane.managed's
#: RUNTIME_MODES; the CLI never imports the server's domain modules, so the
#: three-element ladder is duplicated on purpose with this note.
#: ``plan`` is a read-only parallel mode, not a capability step.
MODE_RANK: dict[str, int] = {
    "default": 0,
    "acceptEdits": 1,
    "bypassPermissions": 2,
}


def clamp_runtime_mode(requested: str, ceiling: str | None) -> str:
    """Tighten a requested permission mode to the org ceiling (never widen).

    An unknown requested mode passes through unchanged — the runtime CLI is
    the authority on its own vocabulary; the ceiling only ever lowers a
    KNOWN mode that outranks it.
    """

    if ceiling is None or requested not in MODE_RANK:
        return requested
    if MODE_RANK[requested] > MODE_RANK[ceiling]:
        return ceiling
    return requested


class GateError(Exception):
    """The run is refused (policy unreachable, or nothing survived gating)."""


class GateDecision:
    """Which candidate tools survive the org policy."""

    def __init__(self, allowed: list[str], denied: list[str]) -> None:
        self.allowed = allowed
        self.denied = denied

    @property
    def refused(self) -> bool:
        """True when every candidate was denied — the run makes no sense."""

        return not self.allowed


def gate_tools(
    base_url: str,
    token: str,
    tools: list[str] | tuple[str, ...],
) -> GateDecision:
    """Ask the control plane about each candidate tool; fail closed.

    A structured 403 IS the policy answer (denied); anything else — network
    failure, a dead credential, a server error — refuses the whole run.
    """

    allowed: list[str] = []
    denied: list[str] = []
    for tool in tools:
        try:
            decision = evaluate(base_url, token, f"tool.{tool}")
        except ControlPlaneError as exc:
            if exc.status == 403:
                denied.append(tool)
                continue
            # An unreachable or refusing control plane never widens the gate.
            raise GateError(
                f"policy gate unreachable for tool {tool}: {exc}"
            ) from exc
        if decision.get("effect") == "allow":
            allowed.append(tool)
        else:
            # 'ask' without approval and 'block' are both a no.
            denied.append(tool)
    return GateDecision(allowed, denied)


class RunResult:
    """The parsed tail of one `claude -p --output-format=json` run."""

    def __init__(
        self,
        text: str,
        cost_usd: float | None,
        num_turns: int | None,
        is_error: bool,
        argv: list[str],
        model: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> None:
        self.text = text
        self.cost_usd = cost_usd
        self.num_turns = num_turns
        self.is_error = is_error
        self.argv = argv
        self.model = model
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens

    @property
    def usage_payload(self) -> dict | None:
        """What to report to the control plane, when the run carried usage."""

        if self.model is None or self.input_tokens is None:
            return None
        payload: dict = {
            "model": self.model,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens or 0,
        }
        if self.num_turns is not None:
            payload["requests"] = self.num_turns
        return payload


def build_claude_argv(
    prompt: str,
    *,
    model: str | None = None,
    allowed: list[str] | None = None,
    denied: list[str] | None = None,
    permission_mode: str | None = None,
) -> list[str]:
    """Translate prompt + gate decision into the CLI's launch arguments.

    ``--permission-mode`` evidence (grep -a the claude binary):
    ``--permission-mode acceptEdits`` and the push logic
    ``else if(K==="auto")_.push("--permission-mode auto")``. The mode is
    already clamped by the org ceiling before it reaches here.
    """

    argv = ["claude", "-p", "--output-format", "json"]
    if model:
        argv += ["--model", model]
    if permission_mode:
        argv += ["--permission-mode", permission_mode]
    if allowed:
        argv += ["--allowedTools", *allowed]
    if denied:
        argv += ["--disallowedTools", *denied]
    argv.append(prompt)
    return argv


def build_hermes_argv(
    prompt: str,
    *,
    model: str | None = None,
    allowed: list[str] | None = None,
    usage_file: str | None = None,
) -> list[str]:
    """One gated oneshot turn of Hermes itself (A3-1 multi-runtime).

    ``-t`` is a whitelist: only the toolsets the policy allowed are enabled;
    a denied toolset simply never appears on the flag.
    """

    argv = ["hermes", "-z", prompt]
    if model:
        argv += ["-m", model]
    if allowed:
        argv += ["-t", ",".join(allowed)]
    if usage_file:
        argv += ["--usage-file", usage_file]
    return argv


def run_hermes(
    prompt: str,
    *,
    model: str | None = None,
    allowed: list[str] | None = None,
    usage_dir: str | None = None,
    timeout_s: float = 600.0,
    cwd: str | None = None,
) -> RunResult:
    """Run one gated oneshot turn of Hermes and read its usage report.

    The ``--usage-file`` report (written even on failure) is the billing
    source: model, input/output tokens and api_calls feed the estimated
    report to the control plane.
    """

    import tempfile
    from pathlib import Path

    usage_path: Path | None = None
    if usage_dir:
        usage_path = Path(usage_dir) / "usage-report.json"
    else:
        usage_path = Path(tempfile.gettempdir()) / "hermes-gated-usage.json"
    argv = build_hermes_argv(
        prompt, model=model, allowed=allowed, usage_file=str(usage_path)
    )
    try:
        completed = subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout_s, cwd=cwd, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise GateError(f"hermes timed out after {timeout_s}s") from exc

    usage: dict = {}
    try:
        usage = json.loads(usage_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        usage = {}  # the report is best-effort; a missing file is not fatal

    if completed.returncode != 0:
        raise GateError(
            f"hermes exited {completed.returncode}: "
            f"{completed.stderr.strip()[:400]}"
        )
    cost = usage.get("estimated_cost_usd")
    return RunResult(
        text=completed.stdout.strip(),
        cost_usd=float(cost) if isinstance(cost, (int, float)) else None,
        num_turns=usage.get("api_calls")
        if isinstance(usage.get("api_calls"), int)
        else None,
        is_error=bool(usage.get("failed", False)),
        argv=argv,
        model=usage.get("model") if isinstance(usage.get("model"), str) else None,
        input_tokens=usage.get("input_tokens")
        if isinstance(usage.get("input_tokens"), int)
        else None,
        output_tokens=usage.get("output_tokens")
        if isinstance(usage.get("output_tokens"), int)
        else None,
    )


def run_claude(
    prompt: str,
    *,
    model: str | None = None,
    allowed: list[str] | None = None,
    denied: list[str] | None = None,
    permission_mode: str | None = None,
    timeout_s: float = 300.0,
    cwd: str | None = None,
) -> RunResult:
    """Run one gated, non-interactive Claude Code turn."""

    argv = build_claude_argv(
        prompt, model=model, allowed=allowed, denied=denied,
        permission_mode=permission_mode,
    )
    try:
        completed = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            cwd=cwd,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise GateError(f"claude timed out after {timeout_s}s") from exc

    if completed.returncode != 0:
        raise GateError(
            f"claude exited {completed.returncode}: "
            f"{completed.stderr.strip()[:400]}"
        )
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise GateError("claude returned non-JSON output") from exc
    cost = payload.get("total_cost_usd")
    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    model = payload.get("model") if isinstance(payload.get("model"), str) else None
    return RunResult(
        text=str(payload.get("result", "")),
        cost_usd=float(cost) if isinstance(cost, (int, float)) else None,
        num_turns=payload.get("num_turns")
        if isinstance(payload.get("num_turns"), int)
        else None,
        is_error=bool(payload.get("is_error", False)),
        argv=argv,
        model=model,
        input_tokens=usage.get("input_tokens")
        if isinstance(usage.get("input_tokens"), int)
        else None,
        output_tokens=usage.get("output_tokens")
        if isinstance(usage.get("output_tokens"), int)
        else None,
    )


def build_opencode_argv(prompt: str) -> list[str]:
    """The argv for one non-interactive opencode run.

    Evidence (the sandbox forbids EXECUTING the binary, not reading it):
    `grep -a` over `~/.opencode/bin/opencode` yields the strings
    "opencode run … for non-interactive scripting", "-f file.ts to attach
    files via CLI" and "--attach to connect to a running server". `--json`
    appears 16 times in the binary but never provably on `run` — so no
    JSON output flag is used and the result stays text-level.
    """

    return ["opencode", "run", prompt]


def run_opencode(
    prompt: str,
    *,
    timeout_s: float = 300.0,
    cwd: str | None = None,
) -> RunResult:
    """Run one gated opencode turn; the result is TEXT-level by design.

    No provable structured-output channel → no usage reporting (the
    control-plane report is skipped when `usage_payload` is None, W16).
    """

    argv = build_opencode_argv(prompt)
    try:
        completed = subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout_s, cwd=cwd, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise GateError(f"opencode timed out after {timeout_s}s") from exc
    if completed.returncode != 0:
        raise GateError(
            f"opencode exited {completed.returncode}: "
            f"{completed.stderr.strip()[:400]}"
        )
    return RunResult(
        text=completed.stdout.strip(),
        cost_usd=None,
        num_turns=None,
        is_error=False,
        argv=argv,
    )


__all__ = [
    "DEFAULT_TOOL_CANDIDATES",
    "HERMES_TOOLSET_CANDIDATES",
    "MODE_RANK",
    "GateDecision",
    "GateError",
    "RunResult",
    "build_claude_argv",
    "build_hermes_argv",
    "build_opencode_argv",
    "clamp_runtime_mode",
    "gate_tools",
    "run_claude",
    "run_hermes",
    "run_opencode",
]
