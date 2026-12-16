"""Verify both product remotes agree on commits, tags and release checksums (R2.5, R9.3).

Read-only: uses ``git ls-remote`` and an injectable fetch for the release's
SHA256SUMS document. Exits non-zero on any mismatch so it can gate a release.
"""

from __future__ import annotations

import argparse
import subprocess
from collections.abc import Callable

DEFAULT_GITHUB = "git@github-linggenai:LingGenAI/LingGenAI-enterprise-agentplatform.git"
DEFAULT_GITEE = "git@gitee.com:zhoujiarongs/LingGenAI-EAP.git"


def ls_remote(remote: str, refs: list[str], *, timeout: int = 60) -> dict[str, str]:
    result = subprocess.run(
        ["git", "ls-remote", remote, *refs],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=True,
    )
    found = {}
    for line in result.stdout.splitlines():
        sha, _, ref = line.partition("\t")
        found[ref] = sha
    return found


def compare_refs(
    refs: list[str],
    *,
    github: str = DEFAULT_GITHUB,
    gitee: str = DEFAULT_GITEE,
    reader: Callable[[str, list[str]], dict[str, str]] = ls_remote,
) -> list[dict]:
    """One row per ref: present-on-both and identical, or a mismatch to fix."""

    left = reader(github, refs)
    right = reader(gitee, refs)
    rows = []
    for ref in refs:
        a, b = left.get(ref), right.get(ref)
        rows.append({"ref": ref, "github": a, "gitee": b, "match": a is not None and a == b})
    return rows


def release_checksums_match(url_a: str, url_b: str, *, fetch: Callable[[str], str]) -> bool:
    """Both releases must publish byte-identical SHA256SUMS content."""

    try:
        return fetch(url_a) == fetch(url_b)
    except (OSError, ValueError):
        return False


def main(argv: list[str] | None = None, *, reader: Callable[[str, list[str]], dict[str, str]] = ls_remote) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", action="append", default=[], help="release tag to compare (repeatable)")
    parser.add_argument("--github", default=DEFAULT_GITHUB)
    parser.add_argument("--gitee", default=DEFAULT_GITEE)
    args = parser.parse_args(argv)

    refs = ["refs/heads/main"] + [f"refs/tags/{tag}" for tag in args.tag]
    rows = compare_refs(refs, github=args.github, gitee=args.gitee, reader=reader)
    for row in rows:
        status = "match" if row["match"] else "MISMATCH"
        print(f"{status}  {row['ref']}  github={row['github']} gitee={row['gitee']}")
    return 0 if all(row["match"] for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
