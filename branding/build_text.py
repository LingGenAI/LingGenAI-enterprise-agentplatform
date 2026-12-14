#!/usr/bin/env python3
"""Verify that the admitted source tree contains the committed brand text layer.

Release builds must never rewrite their clean source checkout. After an upstream
merge, maintainers run ``python -m branding.text`` and commit the reviewed diff;
this isolated entry point makes packaging fail if that replay was forgotten.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from branding.text import TextChange, apply_text


def pending_text_changes(repo_root: Path) -> list[TextChange]:
    """Return pending replacements without modifying the admitted source."""
    return apply_text(
        repo_root,
        repo_root / "branding/replacements.json",
        check=True,
    )


def verify_brand_text(repo_root: Path) -> None:
    """Reject a package whose committed sources still need brand replacements."""
    changes = pending_text_changes(repo_root)
    if not changes:
        return
    paths = ", ".join(change.path for change in changes[:10])
    remainder = len(changes) - 10
    suffix = f" (+{remainder} more)" if remainder > 0 else ""
    raise ValueError(
        "brand text replacements are not committed; run `python -m branding.text` "
        f"and review the diff: {paths}{suffix}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=REPO_ROOT)
    args = parser.parse_args()
    source = args.source.resolve()
    verify_brand_text(source)
    print("LingGenAI brand text: committed replacements verified")


if __name__ == "__main__":
    main()
