"""``hermes agents`` — discover local agents and register them in the control plane.

Track A A0: ``discover`` lists agents installed on this host (Hermes profiles,
Claude Code, Codex, OpenCode, WorkBuddy); ``register`` idempotently creates
missing ones in the enterprise control plane (``POST /agents``) by agent name.

Credentials: ``--control-plane`` / ``EAP_CONTROL_PLANE_URL`` and ``--token`` /
``EAP_CONTROL_PLANE_TOKEN`` (the session token needs ``agents.manage``).
Exit codes: 0 ok, 1 control-plane error or partial failure, 2 usage error.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict

from hermes_cli.control_plane_client import (
    ControlPlaneError,
    list_agents,
    register_agent,
)
from hermes_cli.local_agents import (
    LocalAgent,
    discover_local_agents,
    registration_payload,
)

ENV_URL = "EAP_CONTROL_PLANE_URL"
ENV_TOKEN = "EAP_CONTROL_PLANE_TOKEN"


def _resolve_credentials(args) -> tuple[str, str]:
    flag_url = getattr(args, "control_plane", None) or ""
    flag_token = getattr(args, "token", None) or ""
    url = (flag_url or os.environ.get(ENV_URL, "")).strip().rstrip("/")
    token = (flag_token or os.environ.get(ENV_TOKEN, "")).strip()
    return url, token


def _print_discovered(agents: list[LocalAgent]) -> None:
    if not agents:
        print("No local agents found.")
        return
    print(f"Discovered {len(agents)} local agent(s):")
    width = max(len(agent.name) for agent in agents)
    for agent in agents:
        print(f"  {agent.name.ljust(width)}  {agent.description}")


def _discover_command(args) -> int:
    agents = discover_local_agents()
    if getattr(args, "json", False):
        payload = [asdict(agent) for agent in agents]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    _print_discovered(agents)
    return 0


def _missing_credentials() -> int:
    print(
        "Missing control plane credentials: pass --control-plane/--token or set "
        f"{ENV_URL} and {ENV_TOKEN}.",
        file=sys.stderr,
    )
    return 2


ENV_AGENT_TOKEN = "EAP_AGENT_TOKEN"


def _org_runtime_constraints(url: str, token: str) -> tuple[list[str] | None, str | None]:
    """The org's runtime constraints (W20/W29) via GET /agents/self/locked-tools.

    Returns (locked_tools, max_runtime_mode); each is None when unset. A
    transport failure here is NOT fail-closed: the policy gate itself
    (gate_tools) still refuses the run when the control plane is truly
    unreachable — this pre-check only narrows candidates.
    """

    from hermes_cli.control_plane_client import ControlPlaneError, _request

    try:
        constraints = _request(url, token, "GET", "/agents/self/locked-tools")
    except ControlPlaneError:
        return None, None
    locked = constraints.get("locked_tools")
    mode = constraints.get("max_runtime_mode")
    locked_tools = None
    if isinstance(locked, list) and locked:
        locked_tools = [item for item in locked if isinstance(item, str) and item]
    ceiling = mode if isinstance(mode, str) and mode else None
    return locked_tools, ceiling


def _heartbeat_command(args) -> int:
    """One runtime heartbeat (A3-1): liveness + optional model report."""

    from hermes_cli.policy_client import ControlPlaneError, heartbeat

    url = (getattr(args, "control_plane", None) or os.environ.get(ENV_URL, "")).strip().rstrip("/")
    token = (
        getattr(args, "agent_token", None) or os.environ.get(ENV_AGENT_TOKEN, "")
    ).strip()
    if not url or not token:
        print(
            "Missing agent credentials: pass --control-plane/--agent-token or set "
            f"{ENV_URL} and {ENV_AGENT_TOKEN}.",
            file=sys.stderr,
        )
        return 2
    capabilities: dict = {}
    models = getattr(args, "models", None) or []
    if models:
        capabilities["models"] = models
    try:
        result = heartbeat(url, token, capabilities=capabilities or None)
    except ControlPlaneError as exc:
        print(f"Heartbeat failed: {exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    seen = result.get("last_seen_at") or "now"
    print(f"Heartbeat accepted: {result.get('agent_id')} ({result.get('lifecycle_state')})")
    print(f"  last seen: {seen}")
    caps = result.get("runtime_capabilities") or {}
    if caps.get("models"):
        print(f"  models: {', '.join(caps['models'])}")
    return 0


def _run_acp_command(args, url: str, token: str) -> int:
    """One ACP-gated turn: live permission answers via the org policy (W18)."""

    from hermes_cli.acp_client import AcpAgentSession, AcpError

    argv = ["hermes", "acp"]
    try:
        with AcpAgentSession(
            argv, control_plane_url=url or None, agent_token=token or None
        ) as session:
            session.initialize()
            session.new_session(args.prompt)
            result = session.send(args.prompt)
    except AcpError as exc:
        print(f"ACP run failed: {exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps({**result, "permissions": session.permission_log}, ensure_ascii=False, indent=2))
        return 0
    print(result["text"])
    for entry in session.permission_log:
        print(
            f"[permission] {entry.get('kind')}: {entry.get('outcome')} ({entry.get('title')})",
            file=sys.stderr,
        )
    return 0


def _run_command(args) -> int:
    """Enterprise-gated single turn of an external CLI agent (A3-1)."""

    from hermes_cli.agent_runtime import (
        DEFAULT_TOOL_CANDIDATES,
        HERMES_TOOLSET_CANDIDATES,
        GateError,
        clamp_runtime_mode,
        gate_tools,
        run_claude,
        run_hermes,
        run_opencode,
    )

    url = (getattr(args, "control_plane", None) or os.environ.get(ENV_URL, "")).strip().rstrip("/")
    token = (
        getattr(args, "agent_token", None) or os.environ.get(ENV_AGENT_TOKEN, "")
    ).strip()
    runtime = getattr(args, "agent", "claude")
    tools = list(getattr(args, "tools", None) or DEFAULT_TOOL_CANDIDATES)
    if runtime == "hermes":
        tools = list(getattr(args, "tools", None) or HERMES_TOOLSET_CANDIDATES)
    model = (getattr(args, "model", "") or "").strip() or None

    if runtime == "acp":
        return _run_acp_command(args, url, token)

    if url and token:
        # Org constraints first (W20/W29): the lock and mode ceiling win over
        # the user's requests.
        locked, mode_ceiling = _org_runtime_constraints(url, token)
        if locked is not None:
            requested = tools
            tools = [tool for tool in requested if tool in locked]
            if not tools:
                print(
                    "Run refused: the org's locked toolset and the requested "
                    f"tools have no intersection (locked: {', '.join(locked)}).",
                    file=sys.stderr,
                )
                return 1
            print(
                f"Org lock: candidates narrowed to {len(tools)} of {len(requested)} "
                "requested tools"
            )
        if runtime == "claude":
            requested_mode = (getattr(args, "mode", "") or "default").strip() or "default"
            permission_mode = (
                clamp_runtime_mode(requested_mode, mode_ceiling)
                if mode_ceiling is not None
                else requested_mode
            )
            if permission_mode != requested_mode:
                print(
                    f"Org mode ceiling: {requested_mode} clamped to {permission_mode}"
                )
        else:
            permission_mode = None
        try:
            decision = gate_tools(url, token, tools)
        except GateError as exc:
            print(f"Run refused (fail-closed): {exc}", file=sys.stderr)
            return 1
        print(f"Policy gate: {len(decision.allowed)} allowed, {len(decision.denied)} denied")
        if decision.denied:
            print(f"  denied: {', '.join(decision.denied)}")
        if decision.refused:
            print(
                "Run refused: every candidate tool was denied by policy.",
                file=sys.stderr,
            )
            return 1
        allowed, denied = decision.allowed, decision.denied
    else:
        print("Note: no control-plane credentials — running in local mode (ungated).")
        allowed, denied = None, None
        if runtime == "claude":
            permission_mode = (getattr(args, "mode", "") or "default").strip() or "default"
        else:
            permission_mode = None

    try:
        if runtime == "hermes":
            result = run_hermes(args.prompt, model=model, allowed=allowed)
        elif runtime == "opencode":
            # W28: whole-run admission (no per-tool translation channel) and
            # a text-level result — usage reporting is skipped by design.
            result = run_opencode(args.prompt)
        else:
            result = run_claude(
                args.prompt, model=model, allowed=allowed, denied=denied,
                permission_mode=permission_mode,
            )
    except GateError as exc:
        print(f"Run failed: {exc}", file=sys.stderr)
        return 1

    # Estimated billing for the gated run (W16): report tokens when present.
    # A reporting failure never buries the run's own output.
    if url and token and result.usage_payload is not None:
        try:
            from hermes_cli.policy_client import report_usage

            report_usage(url, token, result.usage_payload)
            usage_note = "usage reported to the control plane (estimated)"
        except ControlPlaneError as exc:
            # A reporting failure never buries the run's own output; the
            # transport layer folds every HTTP/URLError into this type.
            usage_note = f"usage reporting failed: {exc}"
        if not getattr(args, "json", False):
            print(f"[{usage_note}]", file=sys.stderr)

    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "text": result.text,
                    "cost_usd": result.cost_usd,
                    "num_turns": result.num_turns,
                    "is_error": result.is_error,
                    "model": result.model,
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                    "argv": result.argv,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if not result.is_error else 1
    print(result.text)
    if result.cost_usd is not None:
        print(f"\n[cost: ${result.cost_usd:.4f} · turns: {result.num_turns}]")
    return 0 if not result.is_error else 1


def _print_register_report(
    registered: list[dict],
    skipped: list[str],
    would_register: list[str],
    failed: list[dict],
) -> None:
    if registered:
        names = ", ".join(f"{item['name']} ({item['id']})" for item in registered)
        print(f"Registered {len(registered)} agent(s): {names}")
    if skipped:
        print(f"Skipped {len(skipped)} (already registered): {', '.join(skipped)}")
    if would_register:
        names = ", ".join(would_register)
        print(f"Would register {len(would_register)} (dry run): {names}")
    for failure in failed:
        print(f"Failed {failure['name']}: {failure['error']}", file=sys.stderr)


def _register_command(args) -> int:
    url, token = _resolve_credentials(args)
    if not url or not token:
        return _missing_credentials()
    agents = discover_local_agents()
    if not agents:
        print("No local agents found; nothing to register.")
        return 0
    try:
        existing = {str(item.get("name", "")) for item in list_agents(url, token)}
    except ControlPlaneError as exc:
        print(f"control plane error: {exc}", file=sys.stderr)
        return 1

    dry_run = bool(getattr(args, "dry_run", False))
    cost_center = getattr(args, "cost_center", "") or ""
    risk_tier = getattr(args, "risk_tier", None) or "medium"
    registered: list[dict] = []
    skipped: list[str] = []
    would_register: list[str] = []
    failed: list[dict] = []
    for agent in agents:
        if agent.name in existing:
            skipped.append(agent.name)
            continue
        if dry_run:
            would_register.append(agent.name)
            continue
        payload = registration_payload(
            agent, cost_center=cost_center, risk_tier=risk_tier
        )
        try:
            created = register_agent(url, token, payload)
        except ControlPlaneError as exc:
            failed.append({"name": agent.name, "error": str(exc)})
            continue
        registered.append({"name": agent.name, "id": str(created.get("id", ""))})

    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "registered": registered,
                    "skipped": skipped,
                    "would_register": would_register,
                    "failed": failed,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        _print_register_report(registered, skipped, would_register, failed)
    return 1 if failed else 0


def agents_command(args) -> int:
    """Dispatch ``hermes agents <subcommand>``."""

    action = getattr(args, "agents_action", None)
    if action == "discover":
        return _discover_command(args)
    if action == "register":
        return _register_command(args)
    if action == "heartbeat":
        return _heartbeat_command(args)
    if action == "run":
        return _run_command(args)
    print(
        "usage: hermes agents <subcommand>\n\n"
        "subcommands:\n"
        "  discover   List local agents found on this host\n"
        "  register   Register missing local agents in the control plane\n"
        "  heartbeat  Send one agent heartbeat to the control plane\n"
        "  run        Run an external CLI agent under policy gating\n"
        "\nRun `hermes agents <subcommand> -h` for details."
    )
    return 2


__all__ = ["ENV_TOKEN", "ENV_URL", "agents_command"]
