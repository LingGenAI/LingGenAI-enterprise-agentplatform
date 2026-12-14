"""Apply the declarative, idempotent LingGenAI text replacement layer."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

from .globs import glob_match

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = REPO_ROOT / "branding/replacements.json"


@dataclass(frozen=True)
class Replacement:
    old: str
    new: str
    paths: tuple[str, ...]


@dataclass(frozen=True)
class TextChange:
    path: str
    replacements: int


def load_replacements(path: Path = CONFIG_PATH) -> list[Replacement]:
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get("replacements")
    if not isinstance(rows, list) or not rows:
        raise ValueError("replacements must be a non-empty JSON array")
    replacements: list[Replacement] = []
    for row in rows:
        old, new, paths = row.get("old"), row.get("new"), row.get("paths")
        if not isinstance(old, str) or not old or not isinstance(new, str) or not isinstance(paths, list):
            raise ValueError("each replacement requires old, new and paths")
        if old == new:
            raise ValueError(f"replacement does not change text: {old}")
        replacements.append(Replacement(old, new, tuple(paths)))
    return replacements


def target_files(root: Path, patterns: tuple[str, ...]) -> list[Path]:
    files: set[Path] = set()
    for pattern in patterns:
        for path in root.glob(pattern):
            if path.is_file() and glob_match(path.relative_to(root).as_posix(), pattern):
                files.add(path)
    return sorted(files)


def apply_text(root: Path = REPO_ROOT, config_path: Path = CONFIG_PATH, *, check: bool = False) -> list[TextChange]:
    replacements = load_replacements(config_path)
    by_path: dict[Path, list[Replacement]] = {}
    for replacement in replacements:
        for path in target_files(root, replacement.paths):
            by_path.setdefault(path, []).append(replacement)
    changes: list[TextChange] = []
    for path, rules in sorted(by_path.items(), key=lambda item: str(item[0])):
        original = path.read_text(encoding="utf-8")
        updated = original
        count = 0
        for rule in rules:
            occurrences = updated.count(rule.old)
            count += occurrences
            updated = updated.replace(rule.old, rule.new)
        if updated != original:
            changes.append(TextChange(path.relative_to(root).as_posix(), count))
            if not check:
                path.write_text(updated, encoding="utf-8")
    return changes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument("--check", action="store_true", help="report pending replacements without writing")
    args = parser.parse_args()
    changes = apply_text(args.root.resolve(), args.config, check=args.check)
    for change in changes:
        print(f"{change.path}: {change.replacements} replacement(s)")
    print(f"Brand text: {len(changes)} file(s) {'need' if args.check else 'changed'}")
    raise SystemExit(bool(changes) if args.check else False)


if __name__ == "__main__":
    main()
