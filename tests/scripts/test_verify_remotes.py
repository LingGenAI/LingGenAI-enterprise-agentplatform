"""Dual-remote consistency checks (R2.5, R9.3)."""

from __future__ import annotations

import pytest

from scripts.verify_remotes import compare_refs, main, release_checksums_match

REFS = ["refs/heads/main", "refs/tags/v1.0.0"]


def test_compare_refs_detects_match_and_mismatch() -> None:
    def reader(remote: str, refs: list[str]) -> dict[str, str]:
        if remote == "gitee":
            return {"refs/heads/main": "abc", "refs/tags/v1.0.0": "different"}
        return {"refs/heads/main": "abc", "refs/tags/v1.0.0": "def"}

    rows = compare_refs(REFS, github="github", gitee="gitee", reader=reader)
    assert rows[0]["match"] is True
    assert rows[1]["match"] is False

    assert main(["--github", "github", "--gitee", "gitee", "--tag", "v1.0.0"], reader=reader) == 1


def test_compare_refs_flags_missing_on_one_side() -> None:
    rows = compare_refs(
        ["refs/heads/main"],
        github="a",
        gitee="b",
        reader=lambda remote, refs: {} if remote == "b" else {"refs/heads/main": "abc"},
    )
    assert rows[0]["match"] is False


def test_release_checksums_match_requires_identical_documents() -> None:
    fetch = lambda url: "same" if url.endswith("good") else "other"
    assert release_checksums_match("https://a/good", "https://b/good", fetch=fetch)
    assert not release_checksums_match("https://a/good", "https://b/bad", fetch=fetch)

    def broken(url: str) -> str:
        raise OSError("offline")

    assert not release_checksums_match("https://a", "https://b", fetch=broken)
