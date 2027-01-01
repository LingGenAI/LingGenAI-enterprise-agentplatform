"""Policy/heartbeat client for agent runtimes (A3-1 first slice).

This is the thin, stdlib-only library an agent runtime (Hermes' own tool
layer today, external CLI adapters later) uses to talk to the enterprise
control plane with its machine credential:

- ``evaluate`` — a read-only "may I do this?" probe;
- ``enforce``  — the action gate (allow / ask→approval / block→403);
- ``heartbeat``— liveness + capability reporting.

Credentials come from ``EAP_CONTROL_PLANE_URL`` / ``EAP_AGENT_TOKEN`` (or
explicit arguments). Failures raise :class:`ControlPlaneError` with a
printable message; the enforcement 403 carries a structured ``detail``
dict which is flattened into a readable reason.
"""

from __future__ import annotations

from .control_plane_client import ControlPlaneError, _request

__all__ = [
    "ControlPlaneError",
    "enforce",
    "evaluate",
    "heartbeat",
    "report_usage",
]


def evaluate(
    base_url: str,
    token: str,
    action: str,
    resource: str | None = None,
) -> dict:
    """``POST /policy/evaluate`` — the read-only decision probe."""

    body: dict = {"agent_id": None, "action": action}
    if resource:
        body["resource"] = resource
    return _request(base_url, token, "POST", "/policy/evaluate", body)


def enforce(
    base_url: str,
    token: str,
    action: str,
    payload: dict | None = None,
    resource: str | None = None,
) -> dict:
    """``POST /policy/enforce`` — the action gate for this runtime.

    A blocked action raises :class:`ControlPlaneError` whose message carries
    the readable reason and the rule that hit.
    """

    body: dict = {"action": action}
    if payload is not None:
        body["payload"] = payload
    if resource:
        body["resource"] = resource
    return _request(base_url, token, "POST", "/policy/enforce", body)


def heartbeat(
    base_url: str,
    token: str,
    capabilities: dict | None = None,
) -> dict:
    """``POST /agents/self/heartbeat`` — liveness + capability report.

    The agent id is derived server-side from the token; a 401 means the
    credential is gone (expired, revoked, or the agent was suspended/retired)
    and the runtime should stand down.
    """

    return _request(
        base_url,
        token,
        "POST",
        "/agents/self/heartbeat",
        {"capabilities": capabilities} if capabilities is not None else {},
    )


def report_usage(
    base_url: str,
    token: str,
    usage: dict,
) -> dict:
    """``POST /agents/self/usage`` — estimated billing for a gated CLI run.

    ``usage`` carries ``model``/``input_tokens``/``output_tokens`` (and
    optionally a client-chosen ``request_id`` for idempotent retries).
    """

    return _request(base_url, token, "POST", "/agents/self/usage", usage)
