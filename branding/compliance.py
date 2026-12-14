"""Audit product-visible files for upstream brand terms.

Usage: ``python -m branding.compliance`` from the repository root. The JSON
configuration is intentionally explicit: compatibility exemptions name both a
path and a term instead of disabling an entire scan.

Comment lines are not product-visible. Skipping them keeps the audit pointed at
strings a customer can actually read, so a maintainer comment that explains
upstream behaviour never blocks a release.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

from .globs import glob_match, matches_any

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = REPO_ROOT / "branding/compliance.json"
TEXT_SUFFIXES = {".cjs", ".css", ".html", ".js", ".json", ".jsx", ".md", ".mjs", ".svg", ".ts", ".tsx", ".txt", ".xml", ".yaml", ".yml"}


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    term: str
    excerpt: str


def matches(path: str, patterns: Iterable[str]) -> bool:
    return matches_any(path, tuple(patterns))


def load_config(path: Path = CONFIG_PATH) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    required = {"scan_paths", "scan_excludes", "reserved_terms", "allowlist"}
    missing = required.difference(data)
    if missing:
        raise ValueError(f"brand compliance config is missing: {', '.join(sorted(missing))}")
    if not all(isinstance(data[key], list) for key in required):
        raise ValueError("brand compliance lists must be JSON arrays")
    return data


def candidate_files(root: Path, config: dict) -> list[Path]:
    files: dict[str, Path] = {}
    for configured in config["scan_paths"]:
        target = root / configured
        candidates = target.rglob("*") if target.is_dir() else [target]
        for path in candidates:
            if not path.is_file() or path.suffix not in TEXT_SUFFIXES:
                continue
            relative = path.relative_to(root).as_posix()
            if not matches(relative, config["scan_excludes"]):
                files[relative] = path
    return [files[relative] for relative in sorted(files)]


def allowed(path: str, term: str, config: dict) -> bool:
    return any(
        glob_match(path, entry["path"]) and entry["term"] == term
        for entry in config["allowlist"]
    )


def is_comment_line(line: str) -> bool:
    """True for a line that carries no product-visible text."""
    stripped = line.strip()
    return (
        stripped.startswith("//")
        or stripped.startswith("/*")
        or stripped.startswith("*/")
        or stripped.startswith("* ")
        or stripped == "*"
        or stripped.startswith("#")
        or stripped.startswith("<!--")
    )


def scan_file(path: Path, root: Path, config: dict) -> list[Finding]:
    relative = path.relative_to(root).as_posix()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError:
        return []
    findings: list[Finding] = []
    for number, line in enumerate(lines, start=1):
        if is_comment_line(line):
            continue
        for term in config["reserved_terms"]:
            if term.casefold() in line.casefold() and not allowed(relative, term, config):
                findings.append(Finding(relative, number, term, line.strip()[:240]))
    return findings


def scan(root: Path = REPO_ROOT, config_path: Path = CONFIG_PATH) -> list[Finding]:
    config = load_config(config_path)
    findings: list[Finding] = []
    for path in candidate_files(root, config):
        findings.extend(scan_file(path, root, config))
    return findings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument("--json", action="store_true", dest="json_output")
    args = parser.parse_args()
    findings = scan(args.root.resolve(), args.config)
    if args.json_output:
        print(json.dumps([asdict(finding) for finding in findings], ensure_ascii=False, indent=2))
    else:
        for finding in findings:
            print(f"{finding.path}:{finding.line}: {finding.term}: {finding.excerpt}")
        print(f"Brand compliance: {len(findings)} unresolved finding(s)")
    raise SystemExit(bool(findings))


if __name__ == "__main__":
    main()
