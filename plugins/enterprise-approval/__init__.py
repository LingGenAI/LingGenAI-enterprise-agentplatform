"""Enterprise control-plane approval transport (Hermes side, self-contained).

Selected via ``security.approval.transport: enterprise-control-plane``. The
host hands us a redacted ``ApprovalRequest``; we submit a ``tool.high_risk``
approval to the control plane, poll for the human decision and return the
correlated response. Every error path is a denial — never a silent allow.
Only stdlib + the plugin ``ctx`` are used (no core imports).
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

TRANSPORT_NAME = "enterprise-control-plane"
_HTTP_TIMEOUT = 10
_SESSION_ENV = "LINGGEN_ENTERPRISE_AUTH_FILE"


def _http(method: str, url: str, token: str, payload: dict | None) -> dict:
    request = Request(
        url,
        data=None if payload is None else json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method=method,
    )
    with urlopen(request, timeout=_HTTP_TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


def _await_control_plane(section: dict, request) -> str:
    """Submit then poll. Returns the control-plane terminal status string."""

    base = str(section["url"]).rstrip("/")
    token = section["token"]
    submitted = _http(
        "POST",
        f"{base}/approvals",
        token,
        {
            "trigger": "tool.high_risk",
            "payload": {
                "command": request.command,
                "description": request.description,
                "pattern_key": request.pattern_key,
                "request_id": request.request_id,
                "digest": request.digest,
            },
        },
    )
    request_id = submitted["id"]
    interval = float(section.get("poll_interval", 2.0))
    deadline = time.monotonic() + float(request.timeout_seconds)
    while True:
        status = _http("GET", f"{base}/approvals/{request_id}", token, None).get("status")
        if status in ("approved", "rejected", "cancelled", "expired", "completed"):
            return status
        if time.monotonic() >= deadline:
            return "expired"
        time.sleep(min(interval, max(deadline - time.monotonic(), 0.0)))


def _session_file_section() -> dict:
    """Read the desktop login session (main-process-owned, 0600) without exposing it.

    The desktop writes the bearer token there and rotates it; the plugin reads it
    on every approval so no long-lived copy sits in config.yaml. A cached expired
    license fails closed immediately.
    """

    raw_path = os.environ.get(_SESSION_ENV, "").strip()
    if not raw_path:
        return {}
    try:
        data = json.loads(Path(raw_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    url = data.get("control_plane_url")
    token = data.get("token")
    if not isinstance(url, str) or not isinstance(token, str) or not url or not token:
        return {}
    license = data.get("license")
    if isinstance(license, dict) and (license.get("phase") == "expired" or license.get("usable") is False):
        logger.warning("desktop session license is not usable; denying enterprise approval")
        return {}
    return {"url": url, "token": token}


def _resolve_section(ctx) -> dict:
    section = (ctx.get_config("enterprise", {}) or {}).get("control_plane") or {}
    if section.get("url") and section.get("token"):
        return section
    inherited = _session_file_section()
    if inherited:
        poll_interval = section.get("poll_interval", 2.0)
        return {**inherited, "poll_interval": poll_interval}
    return section


def register(ctx) -> None:
    def present(request):
        section = _resolve_section(ctx)
        if not section.get("url") or not section.get("token"):
            logger.error("enterprise approval transport selected but enterprise.control_plane is unconfigured")
            return request.respond("deny")
        try:
            outcome = _await_control_plane(section, request)
        except Exception:  # fail closed: never allow on transport failure
            logger.exception("enterprise approval transport failed; denying")
            return request.respond("deny")
        if outcome == "approved":
            return request.respond("once")
        logger.info("enterprise approval request ended as %s", outcome)
        return request.respond("deny")

    ctx.register_approval_transport(TRANSPORT_NAME, present)
