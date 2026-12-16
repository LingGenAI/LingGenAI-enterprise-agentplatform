#!/usr/bin/env python3
"""Publish a slim product snapshot of the current Git tree to Gitee.

The GitHub product repository keeps the full upstream history. Gitee gets a
linear sequence of snapshot commits instead: the first is a root commit of the
current tree, and each later run adds one commit whose only parent is the
previous snapshot. Upstream commits never become reachable on Gitee.
"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SLIM_REF = "refs/heads/gitee-slim"


def git(*args: str, check: bool = True, input_text: str | None = None, timeout: int = 120) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=REPO_ROOT,
        check=check,
        input=input_text,
        text=True,
        capture_output=True,
        timeout=timeout,
    )
    return result.stdout.strip()


def remote_head(remote: str, branch: str) -> str | None:
    output = git("ls-remote", remote, f"refs/heads/{branch}")
    return output.split()[0] if output else None


def snapshot_commit(source: str, parent: str | None, message: str | None) -> tuple[str, str]:
    source_sha = git("rev-parse", "--verify", f"{source}^{{commit}}")
    tree = git("rev-parse", f"{source_sha}^{{tree}}")
    if parent and git("rev-parse", f"{parent}^{{tree}}") == tree:
        return "", tree
    if message is None:
        subject = git("log", "-1", "--format=%s", source_sha)
        if parent:
            message = f"sync: {subject}\n\nSource: {source_sha}"
        else:
            message = (
                "chore: initialize LingGenAI-EAP slim mirror\n\n"
                f"Source: {source_sha}\n"
                "Full history: github.com/LingGenAI/LingGenAI-enterprise-agentplatform"
            )
    args = ["commit-tree", tree]
    if parent:
        args.extend(["-p", parent])
    commit = git(*args, input_text=message + "\n")
    return commit, tree


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="HEAD", help="full-history ref to snapshot")
    parser.add_argument("--remote", default="gitee")
    parser.add_argument("--branch", default="main", help="remote branch to publish")
    parser.add_argument("--message", help="override the snapshot commit message")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    parent = git("rev-parse", "--verify", "--quiet", SLIM_REF, check=False) or None
    commit, tree = snapshot_commit(args.source, parent, args.message)
    if not commit:
        print(f"gitee-slim: tree unchanged at {tree}; nothing to publish")
        return

    print(f"gitee-slim: {commit[:12]} tree {tree[:12]} parent {parent[:12] if parent else 'root'}")
    if args.dry_run:
        return

    git("push", args.remote, f"{commit}:refs/heads/{args.branch}", timeout=1800)
    published = remote_head(args.remote, args.branch)
    if published != commit:
        raise SystemExit(f"error: {args.remote} {args.branch} is {published}, expected {commit}")
    git("update-ref", SLIM_REF, commit)
    print(f"ok: {args.remote}/{args.branch} at {commit}")


if __name__ == "__main__":
    main()
