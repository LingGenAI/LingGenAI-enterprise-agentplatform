"""Control-plane approval client and the plugin-install gate (fail-closed)."""

from __future__ import annotations

import pytest

from control_plane.approval_client import ApprovalClient, ApprovalUnavailable
from control_plane.enterprise_gates import PluginInstallRefused, gate_plugin_install


def _client(calls: list, responses: list[dict]) -> ApprovalClient:
    def http(method: str, url: str, token: str, payload: dict | None) -> dict:
        calls.append((method, url, token, payload))
        return responses.pop(0)

    return ApprovalClient("https://cp.example.com/", "tok", http=http, poll_interval=0)


def test_client_submits_polls_and_executes() -> None:
    calls: list = []
    client = _client(calls, [{"id": "appr-1"}, {"status": "pending"}, {"status": "approved"}, {"payload": {"x": 1}}])
    submitted = client.submit("plugin.install", {"identifier": "demo"})
    assert submitted["id"] == "appr-1"
    assert calls[0] == (
        "POST", "https://cp.example.com/approvals", "tok",
        {"trigger": "plugin.install", "payload": {"identifier": "demo"}},
    )
    assert client.wait_for_decision("appr-1", timeout_seconds=30) == "approved"
    assert client.execute("appr-1") == {"payload": {"x": 1}}


def test_wait_for_decision_times_out_as_expired() -> None:
    client = _client([], [{"status": "pending"}])
    # One poll, then the deadline is already in the past.
    assert client.wait_for_decision("appr-1", timeout_seconds=0) == "expired"


def test_transport_errors_are_fail_closed() -> None:
    def broken(method: str, url: str, token: str, payload: dict | None) -> dict:
        raise ApprovalUnavailable("control plane unreachable: boom")

    client = ApprovalClient("https://cp.example.com", "tok", http=broken)
    with pytest.raises(ApprovalUnavailable):
        client.submit("plugin.install", {})


def test_plugin_install_gate(monkeypatch) -> None:
    # Unconfigured: stock upstream behaviour, no HTTP at all.
    monkeypatch.setattr(
        "control_plane.enterprise_gates.control_plane_settings", lambda: None
    )
    gate_plugin_install("demo")

    section = {"url": "https://cp.example.com", "token": "tok"}
    monkeypatch.setattr(
        "control_plane.enterprise_gates.control_plane_settings", lambda: section
    )

    class StubClient:
        outcome = "approved"
        error: Exception | None = None

        def __init__(self, url, token, **kwargs):
            assert url == section["url"] and token == section["token"]

        def submit(self, trigger, payload):
            assert trigger == "plugin.install"
            return {"id": "appr-1"}

        def wait_for_decision(self, request_id, *, timeout_seconds):
            if self.error:
                raise self.error
            return self.outcome

    monkeypatch.setattr("control_plane.enterprise_gates.ApprovalClient", StubClient)
    gate_plugin_install("demo")

    StubClient.outcome = "rejected"
    with pytest.raises(PluginInstallRefused, match="rejected"):
        gate_plugin_install("demo")

    StubClient.outcome = "approved"
    StubClient.error = ApprovalUnavailable("down")
    with pytest.raises(PluginInstallRefused, match="unavailable"):
        gate_plugin_install("demo")


def test_cmd_install_gate_runs_before_any_source_resolution(monkeypatch) -> None:
    from hermes_cli import plugins_cmd_install

    def refuse(identifier):
        raise PluginInstallRefused("denied by policy")

    monkeypatch.setattr("control_plane.enterprise_gates.gate_plugin_install", refuse)
    monkeypatch.setattr(
        "control_plane.enterprise_gates.PluginInstallRefused", PluginInstallRefused
    )
    monkeypatch.setattr(
        plugins_cmd_install,
        "_announce_source",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("must not reach network")),
    )
    with pytest.raises(SystemExit):
        plugins_cmd_install.cmd_install("https://github.com/example/demo")
