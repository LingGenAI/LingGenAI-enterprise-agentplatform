#!/usr/bin/env python3
"""Overlay the approved LingGenAI assets on a prepared desktop icon bundle.

The upstream desktop bundler regenerates Hermes artwork into ``--icons`` before
electron-builder runs. This script replays the product brand layer over that
generated tree so a packaged build cannot silently revert to upstream icons.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from branding.assets import asset_outputs, write_if_changed  # noqa: E402


def overlay_build_assets(repo_root: Path, out_root: Path) -> list[Path]:
    """Write branded desktop assets into an upstream-generated icon tree."""
    changed: list[Path] = []
    for source, data in asset_outputs(repo_root).items():
        relative = source.relative_to(repo_root)
        if relative.parts[:2] != ("apps", "desktop"):
            continue
        destination = out_root / relative
        if write_if_changed(destination, data):
            changed.append(destination)
    return changed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=REPO_ROOT)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    changed = overlay_build_assets(args.source.resolve(), args.out.resolve())
    print(f"LingGenAI build assets: {len(changed)} file(s) changed")


if __name__ == "__main__":
    main()
