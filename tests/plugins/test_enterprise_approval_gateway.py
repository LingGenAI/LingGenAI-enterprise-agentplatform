"""Enterprise approval through the REAL upstream gateway transport path (R11.2).

IM channels (private chat / group @) reuse the same host approval pipeline, so
this exercises the exact seam a mobile entry hits: selected plugin transport →
redacted request → enterprise control plane decision → host-owned choice.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from approval import prompt as approval_prompt
from tests.plugins.test_enterprise_approval import _Ctx, _load_plugin


@pytest.fixture
def plugin():
    return _load_plugin()


def _select_enterprise_transport(monkeypatch, present) -> None:
    monkeypatch.setattr(
        approval_prompt._ctx,
        "_get_approval_transport_config",
        lambda: ("enterprise-control-plane", None),
    )
    monkeypatch.setattr(
        approval_prompt,
        "get_plugin_manager",
        lambda: SimpleNamespace(
            get_approval_transport=lambda name: SimpleNamespace(present=present)
        ),
    )


def _present():
    return approval_prompt._present_with_selected_transport(
        command="rm -rf /tmp/demo",
        description="dangerous delete",
        pattern_key="rm_rf",
        pattern_keys=["rm_rf"],
        session_key="session-1",
        surface="gateway:weixin",
        allow_session=True,
        allow_permanent=True,
    )


def test_gateway_approval_maps_approved_to_once(monkeypatch, plugin) -> None:
    ctx = _Ctx({"enterprise": {"control_plane": {"url": "https://cp.example.com", "token": "t"}}})
    plugin.register(ctx)
    present = ctx.transports["enterprise-control-plane"]
    _select_enterprise_transport(monkeypatch, present)
    monkeypatch.setattr(plugin, "_await_control_plane", lambda section, request: "approved")

    result = _present()
    assert result["selected"] is True
    assert result["choice"] == "once"


def test_gateway_approval_denies_on_rejection_and_transport_failure(
    monkeypatch, plugin
) -> None:
    ctx = _Ctx({"enterprise": {"control_plane": {"url": "https://cp.example.com", "token": "t"}}})
    plugin.register(ctx)
    present = ctx.transports["enterprise-control-plane"]
    _select_enterprise_transport(monkeypatch, present)

    monkeypatch.setattr(plugin, "_await_control_plane", lambda section, request: "rejected")
    assert _present()["choice"] == "deny"

    def down(section, request):
        raise OSError("control plane unreachable")

    monkeypatch.setattr(plugin, "_await_control_plane", down)
    assert _present()["choice"] == "deny"  # fail-closed, no builtin fallback


def test_gateway_approval_denies_when_transport_not_registered(monkeypatch) -> None:
    monkeypatch.setattr(
        approval_prompt._ctx,
        "_get_approval_transport_config",
        lambda: ("enterprise-control-plane", None),
    )
    monkeypatch.setattr(
        approval_prompt,
        "get_plugin_manager",
        lambda: SimpleNamespace(get_approval_transport=lambda name: None),
    )
    result = _present()
    assert result["choice"] == "deny"
