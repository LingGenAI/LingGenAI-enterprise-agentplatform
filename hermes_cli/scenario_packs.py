"""Bundled LingGen Market scenario packs.

A scenario pack is a curated directory under ``market/scenarios/<id>/`` with a
``scenario.yaml`` manifest, one or more SKILL.md skills, an optional prompt, and
golden evaluation cases. Installing a pack copies its local skills (plus any
locally available ``market_skills`` such as ``llm-wiki``) into the active
profile's skills tree and records provenance in ``$HERMES_HOME/scenarios.json``.

Market plugins and connectors named by the manifest are surfaced as linked
dependencies; they are installed through their own Market / Connections flows.
"""

from __future__ import annotations

import json
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import yaml

from hermes_constants import get_hermes_home

_LOCK = threading.Lock()
_STATE_FILE = "scenarios.json"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def scenarios_root() -> Path:
    return _repo_root() / "market" / "scenarios"


def _state_path(home: Path) -> Path:
    return home / _STATE_FILE


def _read_state(home: Path) -> dict[str, Any]:
    path = _state_path(home)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(home: Path, state: dict[str, Any]) -> None:
    home.mkdir(parents=True, exist_ok=True)
    path = _state_path(home)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _read_manifest(scenario_dir: Path) -> Optional[dict[str, Any]]:
    manifest_path = scenario_dir / "scenario.yaml"
    if not manifest_path.is_file():
        return None
    try:
        data = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(data, dict):
        return None
    name = str(data.get("id") or "").strip()
    if not name or name != scenario_dir.name:
        return None
    return data


def _scenario_dir(scenario_id: str) -> Path:
    root = scenarios_root().resolve()
    candidate = (root / str(scenario_id).strip()).resolve()
    if candidate.parent != root or not candidate.is_dir():
        raise ValueError(f"Unknown scenario: {scenario_id}")
    if not (candidate / "scenario.yaml").is_file():
        raise ValueError(f"Scenario '{scenario_id}' is missing scenario.yaml")
    return candidate


def _components(manifest: dict[str, Any]) -> dict[str, Any]:
    raw = manifest.get("components")
    if not isinstance(raw, dict):
        raw = {}
    skills = raw.get("skills") if isinstance(raw.get("skills"), list) else []
    return {
        "skills": [
            item for item in skills
            if isinstance(item, dict) and str(item.get("name") or "").strip()
        ],
        "market_skills": [
            str(item) for item in (raw.get("market_skills") or []) if str(item).strip()
        ],
        "plugins": [
            str(item) for item in (raw.get("plugins") or []) if str(item).strip()
        ],
        "connectors": [
            str(item) for item in (raw.get("connectors") or []) if str(item).strip()
        ],
        "agents": [
            str(item) for item in (raw.get("agents") or []) if str(item).strip()
        ],
    }


def _list(payload: str | None) -> list[str]:
    return [str(item).strip() for item in (payload or []) if str(item).strip()] if isinstance(payload, list) else []


def _prompt_text(scenario_dir: Path, manifest: dict[str, Any]) -> str:
    relative = str(manifest.get("prompt_file") or "prompt.md")
    path = (scenario_dir / relative).resolve()
    if scenario_dir.resolve() not in path.parents:
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _readme_text(scenario_dir: Path, manifest: dict[str, Any]) -> str:
    relative = str(manifest.get("readme_file") or "README.md")
    path = (scenario_dir / relative).resolve()
    if scenario_dir.resolve() not in path.parents:
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _find_optional_skill(name: str) -> Optional[Path]:
    # A pack's market skill may live in optional-skills (market-installable) or in
    # bundled skills/ (e.g. llm-wiki ships preinstalled); accept either.
    for folder in ("optional-skills", "skills"):
        root = _repo_root() / folder
        if not root.is_dir():
            continue
        for path in root.glob(f"*/{name}"):
            if path.is_dir() and (path / "SKILL.md").is_file():
                return path
        for path in root.rglob(name):
            if path.is_dir() and (path / "SKILL.md").is_file():
                return path
    return None


def list_scenarios(home: Optional[Path] = None) -> list[dict[str, Any]]:
    """Every bundled scenario with the active profile's installation state."""
    target_home = home or get_hermes_home()
    state = _read_state(target_home)
    root = scenarios_root()
    if not root.is_dir():
        return []
    scenarios: list[dict[str, Any]] = []
    for scenario_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        manifest = _read_manifest(scenario_dir)
        if manifest is None:
            continue
        scenario_id = str(manifest["id"])
        installed = state.get(scenario_id) if isinstance(state.get(scenario_id), dict) else None
        components = _components(manifest)
        skill_names = [str(item.get("name")) for item in components["skills"]]
        scenarios.append({
            "id": scenario_id,
            "name": str(manifest.get("name") or scenario_id),
            "version": str(manifest.get("version") or "0.0.0"),
            "tier": str(manifest.get("tier") or "official"),
            "industry": str(manifest.get("industry") or ""),
            "roles": _list(manifest.get("roles")),
            "description": str(manifest.get("description") or ""),
            "permissions": _list(manifest.get("permissions")),
            "data_boundary": str(manifest.get("data_boundary") or "customer-private"),
            "components": components,
            "skill_names": skill_names,
            "eval_cases": int(manifest.get("eval_cases") or 0),
            "prompt": _prompt_text(scenario_dir, manifest),
            "readme": _readme_text(scenario_dir, manifest),
            "installed": installed is not None,
            "installed_version": str(installed.get("version") or "") if installed else "",
            "installed_at": str(installed.get("installed_at") or "") if installed else "",
            "installed_skills": list(installed.get("skills") or []) if installed else [],
        })
    return scenarios


def _install_skill_dir(source: Path, target: Path) -> None:
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, target)


def install_scenario(scenario_id: str, home: Optional[Path] = None) -> dict[str, Any]:
    """Copy one bundled scenario's skills/prompt into the bound profile home."""
    target_home = home or get_hermes_home()
    scenario_dir = _scenario_dir(scenario_id)
    manifest = _read_manifest(scenario_dir)
    if manifest is None:
        raise ValueError(f"Scenario '{scenario_id}' has an invalid scenario.yaml")
    components = _components(manifest)
    installed_skills: list[str] = []

    with _LOCK:
        for item in components["skills"]:
            name = str(item.get("name") or "").strip()
            category = str(item.get("category") or "general").strip() or "general"
            source = scenario_dir / "skills" / name
            if not (source / "SKILL.md").is_file():
                continue
            target = target_home / "skills" / category / name
            _install_skill_dir(source, target)
            installed_skills.append(name)

        # Locally shipped Market skills such as llm-wiki can be materialized
        # without a network round-trip; do not overwrite an existing copy.
        for name in components["market_skills"]:
            source = _find_optional_skill(name)
            if source is None:
                continue
            category = source.parent.name
            target = target_home / "skills" / category / name
            if not target.exists():
                _install_skill_dir(source, target)
                if name not in installed_skills:
                    installed_skills.append(name)

        prompt_rel = str(manifest.get("prompt_file") or "prompt.md")
        prompt_source = (scenario_dir / prompt_rel).resolve()
        prompt_path = ""
        if scenario_dir.resolve() in prompt_source.parents and prompt_source.is_file():
            target_prompt = target_home / "scenario-prompts" / f"{scenario_id}.md"
            target_prompt.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(prompt_source, target_prompt)
            prompt_path = str(target_prompt)

        state = _read_state(target_home)
        state[scenario_id] = {
            "name": str(manifest.get("name") or scenario_id),
            "version": str(manifest.get("version") or "0.0.0"),
            "installed_at": datetime.now(timezone.utc).isoformat(),
            "skills": installed_skills,
            "plugins": components["plugins"],
            "connectors": components["connectors"],
            "prompt_path": prompt_path,
        }
        _write_state(target_home, state)

    return {
        "ok": True,
        "scenario_id": scenario_id,
        "installed_skills": installed_skills,
        "prompt_path": prompt_path,
        "pending_plugins": components["plugins"],
        "pending_connectors": components["connectors"],
    }
