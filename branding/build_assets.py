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

from branding.assets import asset_outputs, write_if_changed


STALE_UPSTREAM_ASSETS = (
    "apps/desktop/public/hermes.png",
    "apps/desktop/public/hermes-sprite.png",
    "apps/desktop/public/nous-girl.png",
    "apps/desktop/public/nous-girl-dark.png",
)
STALE_UPSTREAM_DIRS = ("apps/desktop/public/hermes-frames",)


def remove_upstream_logos(out_root: Path) -> None:
    """Drop upstream Hermes logo art the icon generator emitted before packaging."""
    import shutil

    for relative in STALE_UPSTREAM_ASSETS:
        target = out_root / relative
        if target.is_file():
            target.unlink()
    for relative in STALE_UPSTREAM_DIRS:
        target = out_root / relative
        if target.is_dir():
            shutil.rmtree(target)


def overlay_build_assets(repo_root: Path, out_root: Path) -> list[Path]:
    """Write branded desktop assets into an upstream-generated icon tree."""
    changed: list[Path] = []
    remove_upstream_logos(out_root)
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
