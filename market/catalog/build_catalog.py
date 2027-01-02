#!/usr/bin/env python3
"""Build the bundled LingGen Market catalog: market/catalog/{plugins,skills}.json.

The desktop app imports these two files through Vite (see
apps/desktop/src/app/capabilities/catalog/catalog-data.ts), so the Market lists a
curated, offline-capable catalog instead of the upstream public feed:

* plugins — this repo's plugin-catalog/*.yaml, limited to the official and
  verified tiers, plus the LingGen-curated rows in market/catalog/curated/.
* skills — the LingGen-curated rows in market/catalog/curated/skills.json.
  Official optional skills are listed from the local optional-skills/ scan.

Edit the curated rows (or the upstream plugin entries) and run from the repo root:

    python3 market/catalog/build_catalog.py
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

CATALOG_DIR = Path(__file__).resolve().parent
REPO_ROOT = CATALOG_DIR.parents[1]
CURATED_DIR = CATALOG_DIR / "curated"
PLUGIN_CATALOG_DIR = REPO_ROOT / "plugin-catalog"
EXTRACT_PLUGINS = REPO_ROOT / "apps" / "docs" / "scripts" / "extract-plugins.py"

# Upstream's community tier is a ~2,900-entry long tail nobody reviews here; the
# LingGen Market lists the reviewed tiers only (curated community rows come from
# curated/plugins.json instead).
INCLUDED_TIERS = ("official", "verified")

# Fields the desktop catalog reads (apis/desktop/src/app/capabilities/catalog/catalog-data.ts).
PLUGIN_FIELDS = (
    "name",
    "description",
    "tier",
    "category",
    "maintainer",
    "repo",
    "sha",
    "subdir",
    "requiresHermes",
    "platforms",
    "capabilities",
    "docsUrl",
    "version",
    "image",
    "screenshots",
)


def _load_extractor():
    spec = importlib.util.spec_from_file_location("extract_plugins", EXTRACT_PLUGINS)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _compact(row: dict) -> dict:
    """Drop empty fields: 50 upstream entries shrink by ~half and parseCatalog defaults the rest."""

    def empty(value) -> bool:
        if isinstance(value, dict):
            return not any(not empty(item) for item in value.values())
        if isinstance(value, list):
            return not any(not empty(item) for item in value)
        return value is None or value == ""

    return {key: value for key, value in row.items() if not empty(value)}


def _read_curated(kind: str) -> list[dict]:
    path = CURATED_DIR / f"{kind}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def build_plugins() -> list[dict]:
    extractor = _load_extractor()
    curated = _read_curated("plugins")
    curated_names = {row["name"] for row in curated}

    upstream = [
        entry
        for entry in extractor.load_catalog_entries(PLUGIN_CATALOG_DIR)
        if entry["tier"] in INCLUDED_TIERS and entry["name"] not in curated_names
    ]
    # Curated rows lead the list (the Market's feed order is its default sort).
    ordered = sorted(upstream, key=lambda e: (INCLUDED_TIERS.index(e["tier"]), e["name"].lower()))

    return [*curated, *(_compact({key: entry[key] for key in PLUGIN_FIELDS}) for entry in ordered)]


def build_skills() -> list[dict]:
    return _read_curated("skills")


def _write(kind: str, rows: list[dict]) -> None:
    path = CATALOG_DIR / f"{kind}.json"
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {path.relative_to(REPO_ROOT)} ({len(rows)} entries, {path.stat().st_size} bytes)")


def main() -> None:
    _write("plugins", build_plugins())
    _write("skills", build_skills())


if __name__ == "__main__":
    main()
