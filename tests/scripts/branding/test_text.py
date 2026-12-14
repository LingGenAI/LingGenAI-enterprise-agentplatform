"""Replayable brand text replacement contracts."""

import json

from branding.text import apply_text


def test_replacements_are_scoped_idempotent_and_check_is_non_mutating(tmp_path):
    (tmp_path / "ui").mkdir()
    visible = tmp_path / "ui/login.ts"
    visible.write_text("export const title = 'Hermes Agent'", encoding="utf-8")
    internal = tmp_path / "internal.ts"
    internal.write_text("export const title = 'Hermes Agent'", encoding="utf-8")
    config = tmp_path / "replacements.json"
    config.write_text(
        json.dumps({"replacements": [{"old": "Hermes Agent", "new": "LingGenAI", "paths": ["ui/**/*.ts"]}]}),
        encoding="utf-8",
    )

    assert [change.path for change in apply_text(tmp_path, config, check=True)] == ["ui/login.ts"]
    assert "Hermes Agent" in visible.read_text(encoding="utf-8")

    changes = apply_text(tmp_path, config)

    assert [(change.path, change.replacements) for change in changes] == [("ui/login.ts", 1)]
    assert visible.read_text(encoding="utf-8") == "export const title = 'LingGenAI'"
    assert internal.read_text(encoding="utf-8") == "export const title = 'Hermes Agent'"
    assert apply_text(tmp_path, config) == []
