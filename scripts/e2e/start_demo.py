"""Start a disposable E2E environment: control plane + admin console + seed data.

Usage: python3 scripts/e2e/start_demo.py   (from the repository root)
Stops with scripts/e2e/stop_demo.py. Everything lives under scratch/ or .e2e/.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / ".e2e"
DB = STATE / "control_plane.db"
KEYS = STATE / "keys"
PY = os.environ.get("EAP_PYTHON", sys.executable)


def seed() -> None:
    STATE.mkdir(exist_ok=True)
    DB.unlink(missing_ok=True)
    subprocess.run(
        [PY, "-m", "tools.license_issuer.cli", "init", "--out-dir", str(KEYS)],
        cwd=ROOT,
        check=True,
        timeout=120,
    )
    subprocess.run(
        [
            PY, "-m", "tools.license_issuer.cli", "issue",
            "--key", str(KEYS / "issuer-private.pem"),
            "--ledger", str(STATE / "vendor-ledger.db"),
            "--customer", "E2E 演示客户",
            "--seats", "50",
            "--out", str(STATE / "demo-license.json"),
        ],
        cwd=ROOT,
        check=True,
        timeout=120,
    )


def start() -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    env["EAP_DATABASE_PATH"] = str(DB)
    env["EAP_LICENSE_PUBLIC_KEY_PATH"] = str(KEYS / "issuer-public.pem")
    env["EAP_BOOTSTRAP_ADMIN_PASSWORD"] = "admin123"
    env["EAP_BOOTSTRAP_ORG"] = "Acme"
    # Profile provisioning stays inside the disposable home and never installs.
    env["HERMES_HOME"] = str(STATE / "hermes-home")
    env["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
    # 仅演示环境使用的固定 Fernet key（32 字节全零的 base64），生产由 .env 注入。
    env["EAP_CREDENTIAL_ENCRYPTION_KEY"] = "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
    control = subprocess.Popen(
        [PY, "-m", "uvicorn", "control_plane.app:app", "--host", "127.0.0.1", "--port", "8000"],
        cwd=ROOT,
        env=env,
        stdout=open(STATE / "control-plane.log", "w", encoding="utf-8"),
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    web = subprocess.Popen(
        ["pnpm", "--dir", "apps/console", "run", "dev", "--port", "5174", "--strictPort"],
        cwd=ROOT,
        env={**env, "VITE_CONTROL_PLANE_URL": "http://127.0.0.1:8000"},
        stdout=open(STATE / "console.log", "w", encoding="utf-8"),
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    (STATE / "pids").write_text(f"{control.pid}\n{web.pid}\n", encoding="utf-8")
    print(f"control_plane={control.pid} console={web.pid}")
    time.sleep(4)


if __name__ == "__main__":
    seed()
    start()
    subprocess.run(
        [PY, str(ROOT / "scripts/e2e/seed_demo.py")],
        cwd=ROOT,
        env={**os.environ, "EAP_DATABASE_PATH": str(DB), "PYTHONPATH": str(ROOT)},
        check=True,
        timeout=120,
    )
