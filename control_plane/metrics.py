"""Minimal Prometheus text-format metrics for the control plane.

No third-party client library: the server image stays dependency-light and the
surface stays small (request counters, durations, and process facts). Cardinality
is bounded by the registered route patterns, never raw URLs.
"""

from __future__ import annotations

import sys
import threading
from dataclasses import dataclass, field


@dataclass
class Metrics:
    """Process-local counters; rendered as Prometheus text on demand."""

    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _requests: dict[tuple[str, str, int], int] = field(default_factory=dict, repr=False)
    _durations: dict[tuple[str, str], list[float]] = field(default_factory=dict, repr=False)

    def observe(self, method: str, route: str, status: int, seconds: float) -> None:
        key = (method, route, status)
        with self._lock:
            self._requests[key] = self._requests.get(key, 0) + 1
            self._durations.setdefault((method, route), []).append(seconds)

    def render(self, *, product: str, version: str) -> str:
        lines: list[str] = []
        lines.append("# HELP eap_build_info Control plane build identity.")
        lines.append("# TYPE eap_build_info gauge")
        lines.append(f'eap_build_info{{product="{product}",version="{version}"}} 1')
        lines.append("# HELP eap_http_requests_total Requests handled, by method/route/status.")
        lines.append("# TYPE eap_http_requests_total counter")
        with self._lock:
            requests = dict(self._requests)
            durations = {key: list(values) for key, values in self._durations.items()}
        for (method, route, status), count in sorted(requests.items()):
            lines.append(
                f'eap_http_requests_total{{method="{method}",route="{route}",status="{status}"}} {count}'
            )
        lines.append("# HELP eap_http_request_duration_seconds Request duration observations.")
        lines.append("# TYPE eap_http_request_duration_seconds summary")
        for (method, route), values in sorted(durations.items()):
            total = sum(values)
            lines.append(
                f'eap_http_request_duration_seconds_sum{{method="{method}",route="{route}"}} {total:.6f}'
            )
            lines.append(
                f'eap_http_request_duration_seconds_count{{method="{method}",route="{route}"}} {len(values)}'
            )
        try:
            import resource

            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
        except (ImportError, AttributeError):  # pragma: no cover - non-POSIX hosts
            rss = 0
        lines.append("# HELP eap_process_resident_max_bytes Peak resident set size in bytes.")
        lines.append("# TYPE eap_process_resident_max_bytes gauge")
        lines.append(f"eap_process_resident_max_bytes {rss}")
        lines.append("# HELP eap_python_version Python major.minor as a gauge.")
        lines.append("# TYPE eap_python_version gauge")
        lines.append(f"eap_python_version {sys.version_info.major}.{sys.version_info.minor}")
        return "\n".join(lines) + "\n"


__all__ = ["Metrics"]
