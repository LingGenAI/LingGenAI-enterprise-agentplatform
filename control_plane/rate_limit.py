"""In-memory sliding-window rate limiting for sensitive endpoints (W36).

Login is already guarded by the per-account lockout (W30); what remained
unguarded was ISSUANCE — a script hammering ``POST /agents/{id}/tokens`` or
``POST /auth/keys`` would pile up live credentials at machine speed. This
module gives those endpoints a per-actor quota: ``allow()`` answers whether
the Nth call inside the window still fits.

The window state is process memory under one lock — single-worker semantics
(the demo/console deployment model). ``now`` is injectable so tests slide
the window without sleeping. Rate limiting itself is a PROTECTION, not a
governance action: it writes no audit rows (a throttled flood would
otherwise amplify itself into the audit chain).
"""

from __future__ import annotations

import threading
import time
from collections import deque

#: Per-actor issuance quota on the credential endpoints (W36).
ISSUE_RATE_LIMIT = 10
ISSUE_RATE_WINDOW_S = 60.0

_lock = threading.Lock()
_windows: dict[str, deque[float]] = {}


def allow(
    actor_key: str,
    *,
    limit: int = ISSUE_RATE_LIMIT,
    window_s: float = ISSUE_RATE_WINDOW_S,
    now: float | None = None,
) -> bool:
    """Whether this call fits the sliding window for ``actor_key``.

    Callers scope the key per endpoint (e.g. ``"issue-token:<user>"``) so
    quotas never bleed across surfaces. Thread-safe; never raises.
    """

    moment = time.monotonic() if now is None else now
    with _lock:
        window = _windows.get(actor_key)
        if window is None:
            window = deque()
            _windows[actor_key] = window
        cutoff = moment - window_s
        while window and window[0] <= cutoff:
            window.popleft()
        if len(window) >= limit:
            return False
        window.append(moment)
        return True


def reset() -> None:
    """Clear all windows (test isolation)."""

    with _lock:
        _windows.clear()


__all__ = [
    "ISSUE_RATE_LIMIT",
    "ISSUE_RATE_WINDOW_S",
    "allow",
    "reset",
]
