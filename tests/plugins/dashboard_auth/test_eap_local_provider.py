"""EapLocalAuthProvider bridges the dashboard gate to the control plane's local login.

Contract: a control-plane 200 mints a dashboard Session carrying the control-plane token in
attrs; 401/422 is invalid credentials; an unreachable control plane is a ProviderError; the
token and org survive verify/refresh round trips; an unconfigured provider declines
registration so plain Hermes stays untouched.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from hermes_cli.dashboard_auth import InvalidCredentialsError, ProviderError
from plugins.dashboard_auth import eap_local


class _Ctx:
    def __init__(self):
        self.providers = []

    def register_dashboard_auth_provider(self, provider):
        self.providers.append(provider)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    for var in ("CONTROL_PLANE_URL", "ORG", "SECRET", "TTL_SECONDS"):
        monkeypatch.delenv(f"HERMES_DASHBOARD_EAP_LOCAL_{var}", raising=False)
    return tmp_path


class _ControlPlane(BaseHTTPRequestHandler):
    """Stub POST /auth/local/login: 200 with a token, or the status set per-test."""

    status = 200
    body = {"token": "cp-token-1", "expires_at": 1798600000, "user_id": "admin"}
    calls = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        type(self).calls.append(payload)
        self.send_response(type(self).status)
        self.send_header("Content-Type", "application/json")
        raw = json.dumps(type(self).body).encode()
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


@pytest.fixture
def control_plane():
    _ControlPlane.status = 200
    _ControlPlane.calls = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ControlPlane)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    _ControlPlane.calls = []


def _provider(control_plane, secret="s" * 40):
    return eap_local.EapLocalAuthProvider(
        control_plane_url=control_plane, org="默认组织", secret=secret.encode())


def test_unconfigured_provider_declines_registration(home):
    ctx = _Ctx()
    eap_local.register(ctx)
    assert ctx.providers == []
    assert "control_plane_url" in eap_local.LAST_SKIP_REASON


def test_configured_provider_registers(home, monkeypatch):
    monkeypatch.setenv("HERMES_DASHBOARD_EAP_LOCAL_CONTROL_PLANE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("HERMES_DASHBOARD_EAP_LOCAL_ORG", "默认组织")
    monkeypatch.setenv("HERMES_DASHBOARD_EAP_LOCAL_SECRET", "s" * 40)
    ctx = _Ctx()
    eap_local.register(ctx)
    assert len(ctx.providers) == 1
    assert ctx.providers[0].name == "eap-local"


def test_control_plane_login_mints_session_with_token(home, control_plane):
    provider = _provider(control_plane)
    session = provider.complete_password_login(username="admin", password="pw")
    assert session.user_id == "admin"
    assert session.provider == "eap-local"
    assert session.org_id == "默认组织"
    assert session.attrs["eap_control_plane_token"] == "cp-token-1"
    assert session.attrs["eap_control_plane_expires_at"] == "1798600000"
    assert _ControlPlane.calls[-1] == {"org": "默认组织", "username": "admin", "password": "pw"}


def test_control_plane_reject_is_invalid_credentials(home, control_plane):
    _ControlPlane.status = 401
    provider = _provider(control_plane)
    with pytest.raises(InvalidCredentialsError):
        provider.complete_password_login(username="admin", password="wrong")


def test_control_plane_unreachable_is_provider_error(home):
    provider = _provider("http://127.0.0.1:9")
    with pytest.raises(ProviderError):
        provider.complete_password_login(username="admin", password="pw")


def test_session_attrs_survive_verify_and_refresh(home, control_plane):
    provider = _provider(control_plane)
    session = provider.complete_password_login(username="admin", password="pw")
    verified = provider.verify_session(access_token=session.access_token)
    assert verified is not None
    assert verified.attrs["eap_control_plane_token"] == "cp-token-1"
    assert verified.org_id == "默认组织"
    refreshed = provider.refresh_session(refresh_token=session.refresh_token)
    assert refreshed.attrs["eap_control_plane_token"] == "cp-token-1"


def test_revocation_ends_the_session(home, control_plane):
    provider = _provider(control_plane)
    session = provider.complete_password_login(username="admin", password="pw")
    provider.revoke_session(refresh_token=session.refresh_token)
    assert provider.verify_session(access_token=session.access_token) is None
    with pytest.raises(Exception):
        provider.refresh_session(refresh_token=session.refresh_token)
