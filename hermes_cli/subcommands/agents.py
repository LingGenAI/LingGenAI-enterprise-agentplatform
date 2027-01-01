"""``hermes agents`` subcommand parser (Track A A0 local agent discovery)."""

from __future__ import annotations

import argparse

from hermes_cli.subcommands._shared import add_json_flag


def _run(args) -> int:
    from hermes_cli.agents_cmd import agents_command

    return agents_command(args)


def build_agents_parser(subparsers) -> None:
    """Attach the ``agents`` subcommand to ``subparsers``."""

    parser = subparsers.add_parser(
        "agents",
        help="Discover local agents and register them in the enterprise control plane",
        description="Scan this host for agents (Hermes profiles, Claude Code, Codex, "
        "OpenCode, WorkBuddy) and register them in the enterprise control plane. "
        "`register` is idempotent by agent name and needs a session token holding "
        "`agents.manage`.",
        epilog=(
            "Examples:\n"
            "  hermes agents discover\n"
            "  hermes agents discover --json\n"
            "  hermes agents register --control-plane https://cp.example \\\n"
            "      --token $TOKEN\n"
            "  EAP_CONTROL_PLANE_URL=https://cp.example \\\n"
            "      EAP_CONTROL_PLANE_TOKEN=$TOKEN hermes agents register --dry-run\n"
            "\n"
            "Exit codes: 0 ok, 1 control-plane error or partial failure, 2 usage error."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    agents_sub = parser.add_subparsers(dest="agents_action", metavar="<subcommand>")

    discover_parser = agents_sub.add_parser(
        "discover", help="List local agents found on this host"
    )
    add_json_flag(discover_parser, "Emit machine-readable JSON instead of text")
    discover_parser.set_defaults(func=_run)

    register_parser = agents_sub.add_parser(
        "register", help="Register missing local agents in the control plane"
    )
    register_parser.add_argument(
        "--control-plane",
        dest="control_plane",
        metavar="URL",
        help="Control plane base URL (default: $EAP_CONTROL_PLANE_URL)",
    )
    register_parser.add_argument(
        "--token",
        metavar="TOKEN",
        help="Control-plane session token with agents.manage "
        "(default: $EAP_CONTROL_PLANE_TOKEN)",
    )
    register_parser.add_argument(
        "--cost-center",
        dest="cost_center",
        default="",
        help="Cost center recorded on newly registered agents",
    )
    register_parser.add_argument(
        "--risk-tier",
        dest="risk_tier",
        default="medium",
        choices=("low", "medium", "high"),
        help="Risk tier recorded on newly registered agents (default: medium)",
    )
    register_parser.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_true",
        help="Show what would be registered without writing",
    )
    add_json_flag(register_parser, "Emit machine-readable JSON instead of text")
    register_parser.set_defaults(func=_run)

    heartbeat_parser = agents_sub.add_parser(
        "heartbeat",
        help="Send one agent heartbeat to the control plane (runtime liveness)",
    )
    heartbeat_parser.add_argument(
        "--control-plane",
        dest="control_plane",
        metavar="URL",
        help="Control plane base URL (default: $EAP_CONTROL_PLANE_URL)",
    )
    heartbeat_parser.add_argument(
        "--agent-token",
        dest="agent_token",
        metavar="TOKEN",
        help="The agent's machine credential (default: $EAP_AGENT_TOKEN)",
    )
    heartbeat_parser.add_argument(
        "--model",
        dest="models",
        action="append",
        metavar="MODEL",
        help="Model id to report as a runtime capability (repeatable)",
    )
    add_json_flag(heartbeat_parser, "Emit machine-readable JSON instead of text")
    heartbeat_parser.set_defaults(func=_run)

    run_parser = agents_sub.add_parser(
        "run",
        help="Run an external CLI agent under enterprise policy gating",
    )
    run_parser.add_argument(
        "--agent",
        default="claude",
        choices=("claude", "hermes", "acp", "opencode"),
        help="Which runtime to drive (claude-code, hermes itself, hermes acp, or opencode)",
    )
    run_parser.add_argument(
        "--prompt", required=True, metavar="TEXT",
        help="The single prompt to send",
    )
    run_parser.add_argument(
        "--model", default="", metavar="MODEL",
        help="Model override passed to the runtime (optional)",
    )
    run_parser.add_argument(
        "--mode",
        default="default",
        choices=("default", "acceptEdits", "bypassPermissions"),
        help="Claude permission mode (org ceiling clamps it, W29)",
    )
    run_parser.add_argument(
        "--tool",
        dest="tools",
        action="append",
        metavar="TOOL",
        help="Candidate tool to gate (repeatable; default: the common set)",
    )
    run_parser.add_argument(
        "--control-plane",
        dest="control_plane",
        metavar="URL",
        help="Control plane base URL (default: $EAP_CONTROL_PLANE_URL)",
    )
    run_parser.add_argument(
        "--agent-token",
        dest="agent_token",
        metavar="TOKEN",
        help="The agent's machine credential (default: $EAP_AGENT_TOKEN)",
    )
    run_parser.set_defaults(func=_run)

    parser.set_defaults(func=_run)
