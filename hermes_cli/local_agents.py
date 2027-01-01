"""Discovery of locally installed agents (Track A A0, ``hermes agents``).

Filesystem-only — no network, no config parsing, no subprocesses — so
``hermes agents discover`` is fast and safe to run on any host. Each entry maps
to one agent in the enterprise registry (``POST /agents``), whose ``blueprint``
records what was found using home-relative paths (never a username).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# Same markers hermes_constants uses to prove a directory is a real Hermes home.
_HERMES_HOME_MARKERS = ("config.yaml", ".env", "state.db", "sessions")

# (kind, label, candidate paths under the user's home) — presence of any path
# means the agent is installed. WorkBuddy's paths cover Linux/macOS/Windows.
_EXTERNAL_AGENTS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("claude-code", "Claude Code", (".claude", ".claude.json")),
    ("codex", "Codex", (".codex", ".config/codex")),
    ("opencode", "OpenCode", (".config/opencode", ".opencode")),
    (
        "workbuddy",
        "WorkBuddy",
        (
            ".workbuddy",
            "Library/Application Support/WorkBuddy",
            "AppData/Roaming/WorkBuddy",
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class LocalAgent:
    """One agent found on this host, ready for ``hermes agents register``."""

    kind: str
    name: str
    description: str
    blueprint: dict


def _tilde(path: Path, home: Path) -> str:
    """Home-relative display path ("~/.claude") so blueprints carry no username."""

    try:
        return "~/" + path.relative_to(home).as_posix()
    except ValueError:
        return str(path)


def _hermes_profiles(hermes_root: Path, home: Path) -> list[LocalAgent]:
    agents: list[LocalAgent] = []
    named_root = hermes_root / "profiles"
    profile_names: list[str] = []
    if hermes_root.is_dir() and any(
        (hermes_root / marker).exists() for marker in _HERMES_HOME_MARKERS
    ):
        profile_names.append("default")
    if named_root.is_dir():
        for entry in sorted(named_root.iterdir()):
            if entry.is_dir() and not entry.name.startswith("."):
                profile_names.append(entry.name)
    for profile in profile_names:
        profile_home = hermes_root if profile == "default" else named_root / profile
        agents.append(
            LocalAgent(
                kind="hermes",
                name=f"hermes-{profile}",
                description=f"Hermes profile '{profile}'",
                blueprint={
                    "kind": "hermes",
                    "profile": profile,
                    "home": _tilde(profile_home, home),
                },
            )
        )
    return agents


def discover_local_agents(
    *,
    home: Path | None = None,
    hermes_root: Path | None = None,
) -> list[LocalAgent]:
    """Return every agent found on this host (Hermes first, then external CLIs)."""

    resolved_home = Path(home) if home is not None else Path.home()
    if hermes_root is None:
        from hermes_constants import get_default_hermes_root

        hermes_root = (
            get_default_hermes_root(home=resolved_home)
            if home is not None
            else get_default_hermes_root()
        )
    agents = _hermes_profiles(Path(hermes_root), resolved_home)
    for kind, label, relatives in _EXTERNAL_AGENTS:
        found = [
            resolved_home / rel for rel in relatives if (resolved_home / rel).exists()
        ]
        if not found:
            continue
        agents.append(
            LocalAgent(
                kind=kind,
                name=kind,
                description=f"{label} installation",
                blueprint={
                    "kind": kind,
                    "paths": [_tilde(path, resolved_home) for path in found],
                },
            )
        )
    return agents


def registration_payload(
    agent: LocalAgent,
    *,
    cost_center: str = "",
    risk_tier: str = "medium",
) -> dict:
    """``POST /agents`` body for a discovered agent (owner defaults to the caller)."""

    return {
        "name": agent.name,
        "description": agent.description,
        "cost_center": cost_center,
        "risk_tier": risk_tier,
        "blueprint": agent.blueprint,
    }


__all__ = [
    "LocalAgent",
    "discover_local_agents",
    "registration_payload",
]
