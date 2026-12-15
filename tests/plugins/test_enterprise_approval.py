"""Enterprise approval transport plugin: registration and fail-closed decisions."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from hermes_cli.approval_transport import ApprovalRequest

_MODULE_PATH = Path(__file__).parents[2] / "plugins" / "enterprise-approval" / "__init__.py"


def _load_plugin():
    spec = importlib.util.spec_from_file_location("enterprise_approval", _MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Ctx:
    def __init__(self, config: dict | None = None) -> None:
        self.config = config or {}
        self.transports: dict[str, object] = {}

    def get_config(self, key: str, default=None):
        return self.config.get(key, default)

    def register_approval_transport(self, name: str, present_fn) -> None:
        self.transports[name] = present_fn


def _request() -> ApprovalRequest:
    return ApprovalRequest.create(
        command="rm -rf /tmp/demo",
        description="dangerous delete",
        pattern_key="rm_rf",
        pattern_keys=("rm_rf",),
        session_key="session-1",
        surface="cli",
        allow_session=True,
        allow_permanent=True,
        timeout_seconds=5,
    )


def test_register_installs_named_transport() -> None:
    module = _load_plugin()
    ctx = _Ctx()
    module.register(ctx)
    assert set(ctx.transports) == {"enterprise-control-plane"}


def test_present_maps_outcomes_and_never_fails_open(monkeypatch) -> None:
    module = _load_plugin()
    ctx = _Ctx({"enterprise": {"control_plane": {"url": "https://cp.example.com", "token": "t"}}})
    module.register(ctx)
    present = ctx.transports["enterprise-control-plane"]
    request = _request()

    monkeypatch.setattr(module, "_await_control_plane", lambda section, req: "approved")
    decision = present(request)
    assert decision.choice == "once"
    assert decision.request_id == request.request_id and decision.request_digest == request.digest

    for outcome in ("rejected", "expired", "cancelled"):
        monkeypatch.setattr(module, "_await_control_plane", lambda section, req, o=outcome: o)
        assert present(request).choice == "deny"

    def broken(section, req):
        raise OSError("control plane down")

    monkeypatch.setattr(module, "_await_control_plane", broken)
    assert present(request).choice == "deny"

    unconfigured = _Ctx()
    module.register(unconfigured)
    assert unconfigured.transports["enterprise-control-plane"](request).choice == "deny"


def test_submission_carries_redacted_request_fields(monkeypatch) -> None:
    module = _load_plugin()
    calls: list = []

    def http(method: str, url: str, token: str, payload: dict | None) -> dict:
        calls.append((method, url, payload))
        if method == "POST":
            return {"id": "appr-1"}
        return {"status": "approved"}

    monkeypatch.setattr(module, "_http", http)
    monkeypatch.setattr(module.time, "sleep", lambda _: None)
    section = {"url": "https://cp.example.com", "token": "t", "poll_interval": 0}
    request = _request()
    assert module._await_control_plane(section, request) == "approved"

    method, url, payload = calls[0]
    assert method == "POST" and url == "https://cp.example.com/approvals"
    assert payload["trigger"] == "tool.high_risk"
    assert payload["payload"]["request_id"] == request.request_id
    assert payload["payload"]["digest"] == request.digest
    assert payload["payload"]["command"] == "rm -rf /tmp/demo"
