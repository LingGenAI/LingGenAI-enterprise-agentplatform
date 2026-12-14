"""Packaging verifies committed brand text without mutating source files."""

import json

import pytest

from branding.build_text import pending_text_changes, verify_brand_text
from branding.text import apply_text


def test_build_check_rejects_pending_text_without_writing(tmp_path):
    source = tmp_path / "apps/desktop/src/app/discovery"
    source.mkdir(parents=True)
    visible = source / "first-time-copy.ts"
    visible.write_text("export const title = 'Hermes Agent'", encoding="utf-8")
    config = tmp_path / "branding/replacements.json"
    config.parent.mkdir()
    config.write_text(
        json.dumps({
            "replacements": [{
                "old": "Hermes Agent",
                "new": "LingGenAI-enterprise-agent-platform",
                "paths": ["apps/desktop/src/app/discovery/first-time-copy.ts"],
            }]
        }),
        encoding="utf-8",
    )

    assert [change.path for change in pending_text_changes(tmp_path)] == [
        "apps/desktop/src/app/discovery/first-time-copy.ts"
    ]
    with pytest.raises(ValueError, match="brand text replacements are not committed"):
        verify_brand_text(tmp_path)
    assert visible.read_text(encoding="utf-8") == "export const title = 'Hermes Agent'"

    apply_text(tmp_path, config)

    assert pending_text_changes(tmp_path) == []
    verify_brand_text(tmp_path)
