"""Hermes-side enterprise gates (D2 adapter). Currently: plugin installation.

When ``enterprise.control_plane`` is configured in the Hermes config (``url``,
``token``, optional ``poll_interval``/``timeout_seconds``), ``hermes plugins
install`` must first obtain an approved ``plugin.install`` request from the
control plane. Unconfigured means the stock upstream behaviour; an unreachable
or non-approving control plane always refuses (fail-closed).
"""

from __future__ import annotations

from .approval_client import ApprovalClient, ApprovalUnavailable


class PluginInstallRefused(Exception):
    """The enterprise control plane did not approve this installation."""


def control_plane_settings() -> dict | None:
    """Read the optional enterprise integration config; None when not enabled."""

    from hermes_cli.config import load_config

    config = load_config()
    section = (config.get("enterprise") or {}).get("control_plane") or {}
    if not section.get("url") or not section.get("token"):
        return None
    return section


def gate_plugin_install(identifier: str) -> None:
    """Block ``hermes plugins install`` until the control plane approves it."""

    section = control_plane_settings()
    if section is None:
        return
    client = ApprovalClient(
        section["url"],
        section["token"],
        poll_interval=float(section.get("poll_interval", 2.0)),
    )
    try:
        request = client.submit("plugin.install", {"identifier": identifier})
        outcome = client.wait_for_decision(
            request["id"],
            timeout_seconds=float(section.get("timeout_seconds", 3600)),
        )
    except (ApprovalUnavailable, KeyError, TypeError, ValueError) as exc:
        raise PluginInstallRefused(f"control plane approval unavailable: {exc}") from exc
    if outcome != "approved":
        raise PluginInstallRefused(f"plugin installation {outcome} by the control plane")


def enforce_plugin_install(identifier: str, console) -> None:
    """cmd_install seam: present the refusal and exit without new branches there."""

    from rich.markup import escape

    try:
        gate_plugin_install(identifier)
    except PluginInstallRefused as exc:
        console.print(f"[red]Blocked:[/red] {escape(str(exc))}")
        raise SystemExit(1) from exc


__all__ = [
    "PluginInstallRefused",
    "control_plane_settings",
    "enforce_plugin_install",
    "gate_plugin_install",
]
