"""`hermes enterprise sync`: the control plane's model gateway becomes a named provider row.

The contract: providers.linggen-enterprise points at the control plane's /v1 gateway, its
bearer is a key_cmd (the token stays in the desktop session file, never in config.yaml), and
an absent/expired session or an empty catalogue leaves an existing model setup untouched.
"""

from __future__ import annotations

import http.server
import json
import subprocess
import threading
from datetime import datetime, timedelta, timezone

import pytest

import hermes_yaml as yaml
from hermes_cli import enterprise_sync


class _BootstrapServer:
    """Loopback /me/bootstrap stub: records calls, serves one canned payload."""

    def __init__(self, payload, *, expected_token="sess-token-1"):
        self.payload = payload
        self.expected_token = expected_token
        self.calls: list[tuple[str, str]] = []
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 - http.server API name
                server.calls.append((self.path, self.headers.get("Authorization") or ""))
                if self.headers.get("Authorization") != f"Bearer {server.expected_token}":
                    self.send_response(401)
                    self.end_headers()
                    return
                body = json.dumps(server.payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}/api"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()
        return False


def _bootstrap_payload(*models):
    return {
        "subject": {"username": "admin", "role_ids": ["role-member"]},
        "models": [
            {"name": name, "display_name": display, "provider": "aigateway", "upstream_model": name}
            for name, display in models
        ],
    }


@pytest.fixture
def config_home(tmp_path, monkeypatch):
    """Isolated HERMES_HOME with an existing non-enterprise model selection."""
    home = tmp_path / "hermes"
    home.mkdir()
    (home / "config.yaml").write_text(
        "model:\n  default: personal-model\n  provider: openrouter\n", encoding="utf-8")
    (home / ".env").write_text("", encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.delenv(enterprise_sync.SESSION_FILE_ENV, raising=False)
    return home


def _write_session(home, control_plane_url, *, token="sess-token-1", expires_in=timedelta(hours=5)):
    session = {
        "version": 1,
        "control_plane_url": control_plane_url,
        "token": token,
        "expires_at": (datetime.now(timezone.utc) + expires_in).isoformat(),
        "user": {"username": "admin"},
        "license": None,
    }
    path = home / enterprise_sync.SESSION_FILE_NAME
    path.write_text(json.dumps(session), encoding="utf-8")
    return path


def _config(home):
    return yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))


def test_sync_writes_key_cmd_provider_and_sets_default(config_home):
    payload = _bootstrap_payload(
        ("deepseek-v4-enterprise", "DeepSeek V4 企业版"),
        ("qwen-enterprise", ""),
    )
    with _BootstrapServer(payload) as server:
        _write_session(config_home, server.url)
        result = enterprise_sync.sync(config_home, set_default=True)
        assert server.calls == [("/api/me/bootstrap", "Bearer sess-token-1")]

    assert result.status == "synced"
    assert result.default_model == "deepseek-v4-enterprise"
    cfg = _config(config_home)
    row = cfg["providers"][enterprise_sync.PROVIDER_KEY]
    assert row["base_url"] == f"{server.url}/v1"
    assert row["models"] == ["deepseek-v4-enterprise", "qwen-enterprise"]
    assert row["discover_models"] is False
    assert "api_key" not in row and "api_key_ref" not in row
    assert row["key_cmd"].endswith(str(enterprise_sync.TOKEN_HELPER_RELATIVE[-1]))
    assert cfg["model"] == {
        "default": "deepseek-v4-enterprise",
        "provider": "custom:linggen-enterprise",
    }

    # Idempotent: a second sync rewrites nothing.
    with _BootstrapServer(payload) as server:
        _write_session(config_home, server.url)
        again = enterprise_sync.sync(config_home, set_default=False)
    assert again.status in ("unchanged", "synced")
    assert again.default_applied is False


def test_sync_without_flag_leaves_a_working_personal_model(config_home):
    with _BootstrapServer(_bootstrap_payload(("deepseek-v4-enterprise", "DeepSeek V4 企业版"))) as server:
        _write_session(config_home, server.url)
        enterprise_sync.sync(config_home, set_default=False)
    cfg = _config(config_home)
    assert enterprise_sync.PROVIDER_KEY in cfg["providers"]
    assert cfg["model"]["provider"] == "openrouter"
    assert cfg["model"]["default"] == "personal-model"


def test_key_cmd_helper_prints_session_token_and_runtime_mints_it(config_home):
    with _BootstrapServer(_bootstrap_payload(("deepseek-v4-enterprise", "DeepSeek V4 企业版"))) as server:
        _write_session(config_home, server.url, expires_in=timedelta(hours=2))
        enterprise_sync.sync(config_home, set_default=True)

    helper = enterprise_sync.token_helper_path(config_home)
    assert helper.stat().st_mode & 0o077 == 0
    out = subprocess.run([str(helper)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    printed = json.loads(out.stdout)
    assert printed["access_token"] == "sess-token-1"
    assert 0 < printed["expires_in"] <= 2 * 3600

    from hermes_cli import runtime_provider_custom as rpc

    entry = rpc._get_named_custom_provider("custom:linggen-enterprise")
    assert entry is not None and entry["base_url"].endswith("/api/v1")
    key = rpc._named_entry_key(rpc._rp(), entry, entry["base_url"], str(entry.get("name")))
    assert callable(key)
    minted = key()
    assert (minted[0] if isinstance(minted, tuple) else minted) == "sess-token-1"


def test_missing_or_expired_session_writes_nothing(config_home):
    with pytest.raises(enterprise_sync.EnterpriseSyncError) as absent:
        enterprise_sync.sync(config_home, set_default=True)
    assert absent.value.reason == "no-session"

    _write_session(config_home, "http://127.0.0.1:9/api", expires_in=timedelta(minutes=-1))
    with pytest.raises(enterprise_sync.EnterpriseSyncError) as expired:
        enterprise_sync.sync(config_home, set_default=True)
    assert expired.value.reason == "expired-session"

    cfg = _config(config_home)
    assert "providers" not in cfg

    # The helper refuses an expired session too, so the runtime never sends a dead bearer.
    _write_session(config_home, "http://127.0.0.1:9/api")
    enterprise_sync.write_token_helper(
        enterprise_sync.token_helper_path(config_home),
        config_home / enterprise_sync.SESSION_FILE_NAME,
    )
    _write_session(config_home, "http://127.0.0.1:9/api", expires_in=timedelta(minutes=-1))
    out = subprocess.run([str(enterprise_sync.token_helper_path(config_home))], capture_output=True, text=True, timeout=30)
    assert out.returncode != 0
    assert out.stdout.strip() == ""


def test_empty_catalogue_and_remove(config_home):
    with _BootstrapServer(_bootstrap_payload()) as server:
        _write_session(config_home, server.url)
        empty = enterprise_sync.sync(config_home, set_default=True)
    assert empty.status == "no-models"
    assert "providers" not in _config(config_home)

    with _BootstrapServer(_bootstrap_payload(("deepseek-v4-enterprise", "DeepSeek V4 企业版"))) as server:
        _write_session(config_home, server.url)
        enterprise_sync.sync(config_home, set_default=True)
    removed = enterprise_sync.remove(config_home)
    assert removed.status == "removed"
    cfg = _config(config_home)
    assert "providers" not in cfg
    assert "provider" not in cfg["model"]
    assert cfg["model"].get("default") in (None, "")
    assert not enterprise_sync.token_helper_path(config_home).exists()
