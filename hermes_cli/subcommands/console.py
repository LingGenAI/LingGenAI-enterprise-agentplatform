"""``hermes console`` subcommand parser and entry (cmd_console moved out of
main.py's FILE_LINES ratchet, W38)."""

from __future__ import annotations

from typing import Callable


def build_console_parser(subparsers, *, cmd_console: Callable) -> None:
    """Attach the safe Hermes Console REPL subcommand."""
    console_parser = subparsers.add_parser(
        "console", help="Open the safe Hermes command console",
        description="Open a curated Hermes command REPL. This is not a raw shell and "
            "does not expose the full Hermes CLI.")
    console_parser.set_defaults(func=cmd_console)


def cmd_console(args):
    """Open the safe Hermes command console."""

    from hermes_cli.console_engine import run_console_repl

    return run_console_repl()
