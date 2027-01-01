"""Minimal enterprise control-plane HTTP client for CLI commands.

stdlib-only (urllib) so CLI subcommands never pull the FastAPI stack. Every
failure becomes :class:`ControlPlaneError` with the server's ``detail`` string
and HTTP status, which is what the CLI prints.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

DEFAULT_TIMEOUT_S = 20


class ControlPlaneError(Exception):
    """A control-plane refusal or transport failure, safe to print."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def _error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        parsed = json.loads(exc.read().decode("utf-8") or "{}")
    except (ValueError, OSError):
        return ""
    if not isinstance(parsed, dict):
        return ""
    detail = parsed.get("detail")
    if isinstance(detail, str):
        return detail
    if isinstance(detail, dict):
        # Structured refusals (e.g. policy enforcement 403s): prefer the
        # human-readable error field, else the compact JSON form.
        reason = detail.get("error")
        if isinstance(reason, str):
            suffix = f" (rule: {detail['rule_name']})" if detail.get("rule_name") else ""
            return reason + suffix
        return json.dumps(detail, ensure_ascii=False, sort_keys=True)
    return ""


def _request(
    base_url: str,
    token: str,
    method: str,
    path: str,
    body: dict | None = None,
) -> dict:
    url = base_url.rstrip("/") + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Bearer {token}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=DEFAULT_TIMEOUT_S) as response:
            payload = json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        detail = _error_detail(exc)
        raise ControlPlaneError(detail or f"HTTP {exc.code}", status=exc.code) from exc
    except urllib.error.URLError as exc:
        raise ControlPlaneError(f"control plane unreachable: {exc.reason}") from exc
    if not isinstance(payload, dict):
        raise ControlPlaneError("control plane returned an unexpected response")
    return payload


def list_agents(base_url: str, token: str) -> list[dict]:
    """``GET /agents`` — the org's current roster rows."""

    return list(_request(base_url, token, "GET", "/agents").get("agents", []))


def register_agent(base_url: str, token: str, payload: dict) -> dict:
    """``POST /agents`` — create one draft agent (needs ``agents.manage``)."""

    return _request(base_url, token, "POST", "/agents", payload)


__all__ = [
    "DEFAULT_TIMEOUT_S",
    "ControlPlaneError",
    "list_agents",
    "register_agent",
]
