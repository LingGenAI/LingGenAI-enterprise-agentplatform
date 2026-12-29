"""``hermes enterprise`` subcommand parser.

Follows the pattern of ``hermes_cli/subcommands/verify.py``: parser built here, handler
injected to avoid importing ``main``.
"""

from __future__ import annotations

from typing import Callable

from hermes_cli.subcommands._shared import add_json_flag


def build_enterprise_parser(subparsers, *, cmd_enterprise: Callable) -> None:
    """Attach the ``enterprise`` subcommand to ``subparsers``."""
    enterprise_parser = subparsers.add_parser(
        "enterprise", help="Wire the enterprise control plane's models into this install",
        description="Sync the enterprise control plane's model gateway into this install: "
            "reads the desktop login session, asks GET /me/bootstrap which chat models the "
            "account may call, and writes one named provider row (key_cmd bearer, so no token "
            "lands in config.yaml).")
    enterprise_sub = enterprise_parser.add_subparsers(dest="enterprise_command")
    sync_parser = enterprise_sub.add_parser(
        "sync", help="Fetch the org model catalogue and write the provider row",
        description="Write/refresh the enterprise provider row from GET /me/bootstrap. "
            "Idempotent; writes nothing when there is no session or no visible model.")
    sync_parser.add_argument(
        "--set-default", action="store_true",
        help="Also point the default model at a gateway model (default: only when no provider is set)")
    add_json_flag(sync_parser, "Emit a machine-readable JSON result")
    remove_parser = enterprise_sub.add_parser(
        "remove", help="Drop the enterprise provider row and its key_cmd helper",
        description="Remove the enterprise provider row, its key_cmd helper, and a default "
            "model that pointed at it.")
    add_json_flag(remove_parser, "Emit a machine-readable JSON result")
    enterprise_parser.set_defaults(func=cmd_enterprise, json=False)
    sync_parser.set_defaults(func=cmd_enterprise)
    remove_parser.set_defaults(func=cmd_enterprise)
