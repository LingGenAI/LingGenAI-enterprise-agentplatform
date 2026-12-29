"""`hermes enterprise <command>` — wire the enterprise control plane into this install."""

from __future__ import annotations

import json
import sys

from hermes_cli import enterprise_sync

# States that are a normal, non-failing outcome of asking (exit 0).
_BENIGN_REASONS = frozenset({"no-session"})


def _emit(result: enterprise_sync.SyncResult, as_json: bool) -> None:
    if as_json:
        print(json.dumps(result.as_dict(), ensure_ascii=False))
        return
    print(result.message)
    for model in result.models:
        print(f"  - {model.name} ({model.display_name})")
    if result.default_model:
        suffix = "已设为默认" if result.default_applied else "已是默认"
        print(f"默认模型：{result.default_model}（{suffix}）")


def _emit_error(reason: str, message: str, as_json: bool) -> int:
    if as_json:
        print(json.dumps({"status": reason, "message": message}, ensure_ascii=False))
    else:
        print(f"企业模型接入失败：{message}", file=sys.stderr)
    return 0 if reason in _BENIGN_REASONS else 1


def run_enterprise_command(args) -> int:
    """Entry point for `hermes enterprise ...`; returns the process exit code."""
    as_json = bool(getattr(args, "json", False))
    command = getattr(args, "enterprise_command", None) or "sync"
    if command == "remove":
        _emit(enterprise_sync.remove(), as_json)
        return 0
    try:
        result = enterprise_sync.sync(None, set_default=bool(getattr(args, "set_default", False)))
    except enterprise_sync.EnterpriseSyncError as exc:
        return _emit_error(exc.reason, exc.message, as_json)
    _emit(result, as_json)
    return 0
