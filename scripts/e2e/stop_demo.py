"""Stop the disposable E2E environment started by start_demo.py."""

from __future__ import annotations

import subprocess
from pathlib import Path

STATE = Path(__file__).resolve().parents[2] / ".e2e"

pids = (STATE / "pids").read_text(encoding="utf-8-sig").split()
for pid in pids:
    subprocess.run(["kill", pid], check=False, timeout=10)
print("stopped")
