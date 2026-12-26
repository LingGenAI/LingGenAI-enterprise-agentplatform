"""Run the local LingGen control plane behind Caddy, with a dedicated state directory."""

import os
import secrets
import sys
from pathlib import Path

import uvicorn
from cryptography.fernet import Fernet


def main() -> None:
    state = Path(sys.argv[1]).resolve()
    os.umask(0o077)
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    if state.stat().st_uid != os.getuid() or state.stat().st_mode & 0o077:
        raise RuntimeError("Control directory must be private and owned by this user")
    os.chdir(state)
    for key in tuple(os.environ):
        if key.startswith(("HERMES_", "_HERMES_", "EAP_", "PYTHON", "AUXILIARY_", "TERMINAL_")):
            del os.environ[key]
    database = state / "control_plane.db"
    os.environ.update(HOME=str(state), HERMES_HOME=str(state / "runtime"),
                      EAP_DATABASE_PATH=str(database), HERMES_DISABLE_LAZY_INSTALLS="1")
    key_path = state / "pool.key"
    if not key_path.exists() and not database.exists():
        with key_path.open("xb") as out:
            out.write(Fernet.generate_key())
    os.environ["EAP_CREDENTIAL_ENCRYPTION_KEY"] = key_path.read_text().strip()
    vendor_public = state / "vendor-public.pem"
    if vendor_public.is_file():
        os.environ["EAP_LICENSE_PUBLIC_KEY_PATH"] = str(vendor_public)
    handoff = state / "initial-admin.txt"
    if not database.exists():
        password = secrets.token_urlsafe(24)
        with handoff.open("x", encoding="utf-8") as out:
            out.write(password + "\n")
        os.environ["EAP_BOOTSTRAP_ADMIN_PASSWORD"] = password
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    uvicorn.run("control_plane.app:app", uds=str(state / "api.sock"), access_log=False,
                log_level="error", proxy_headers=False)


if __name__ == "__main__":
    main()
