"""Shared, path-aware glob matching for the brand tooling.

``fnmatch`` treats ``*`` as crossing ``/`` and requires ``**/`` to consume at
least one directory, so ``ui/**/*.ts`` never matched ``ui/login.ts``. Every
brand rule (text replacement scopes and compliance scan excludes) uses this
one matcher instead, where ``**/`` matches zero or more directory levels.
"""

from __future__ import annotations

import re
from functools import lru_cache


@lru_cache(maxsize=None)
def _compiled(pattern: str) -> re.Pattern[str]:
    out: list[str] = []
    index = 0
    length = len(pattern)
    while index < length:
        char = pattern[index]
        if char == "*":
            if pattern.startswith("**/", index):
                out.append("(?:.*/)?")
                index += 3
                continue
            if pattern.startswith("**", index):
                out.append(".*")
                index += 2
                continue
            out.append("[^/]*")
            index += 1
            continue
        if char == "?":
            out.append("[^/]")
            index += 1
            continue
        out.append(re.escape(char))
        index += 1
    return re.compile("".join(out) + r"\Z")


def glob_match(path: str, pattern: str) -> bool:
    """Match a POSIX relative *path* against a path-style glob *pattern*."""

    return _compiled(pattern).match(path) is not None


def matches_any(path: str, patterns: tuple[str, ...] | list[str]) -> bool:
    return any(glob_match(path, pattern) for pattern in patterns)


__all__ = ["glob_match", "matches_any"]
