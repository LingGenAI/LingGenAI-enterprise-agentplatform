"""Synchronous control-plane approval client used by Hermes-side gates (R6.3).

Fail-closed by design: any transport error, non-2xx response or timeout is an
``ApprovalUnavailable``/deny — a gate must never fail open when the control
plane is unreachable (design §8). The HTTP seam is injectable for offline tests.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

#: (method, url, token, json payload|None) -> decoded JSON dict
HttpJson = Callable[[str, str, str, dict | None], dict]


class ApprovalUnavailable(Exception):
    """The control plane cannot be reached or answered with an error."""


def urllib_json(method: str, url: str, token: str, payload: dict | None) -> dict:
    request = Request(
        url,
        data=None if payload is None else json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method=method,
    )
    try:
        with urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:200]
        raise ApprovalUnavailable(f"control plane returned {exc.code}: {detail}") from exc
    except (URLError, OSError, ValueError) as exc:
        raise ApprovalUnavailable(f"control plane unreachable: {exc}") from exc


class ApprovalClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        http: HttpJson = urllib_json,
        poll_interval: float = 2.0,
    ) -> None:
        if not base_url or not token:
            raise ValueError("base_url and token are required")
        self._base = base_url.rstrip("/")
        self._token = token
        self._http = http
        self._poll_interval = poll_interval

    def submit(self, trigger: str, payload: dict) -> dict:
        return self._http(
            "POST", f"{self._base}/approvals", self._token,
            {"trigger": trigger, "payload": payload},
        )

    def get(self, request_id: str) -> dict:
        return self._http("GET", f"{self._base}/approvals/{request_id}", self._token, None)

    def execute(self, request_id: str) -> dict:
        return self._http("POST", f"{self._base}/approvals/{request_id}/execute", self._token, {})

    def wait_for_decision(
        self,
        request_id: str,
        *,
        timeout_seconds: float,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> str:
        """Poll until the request leaves ``pending``. Timeout means denial."""

        deadline = monotonic() + max(timeout_seconds, 0.0)
        while True:
            status = self.get(request_id).get("status")
            if status in ("approved", "rejected", "cancelled", "expired", "completed"):
                return status
            if monotonic() >= deadline:
                return "expired"
            sleep(min(self._poll_interval, max(deadline - monotonic(), 0.0)))


__all__ = ["ApprovalClient", "ApprovalUnavailable", "HttpJson", "urllib_json"]
