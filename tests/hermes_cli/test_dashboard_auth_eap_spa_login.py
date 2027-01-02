"""The enterprise dashboard login serves the LingGen SPA, not Hermes' provider chooser."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hermes_cli import web_server
from hermes_cli.dashboard_auth import clear_providers, register_provider
from plugins.dashboard_auth.eap_local import EapLocalAuthProvider


@pytest.fixture
def eap_login_client(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("LINGGEN_CONTROL_PLANE_URL", "http://127.0.0.1:8000")
    clear_providers()
    register_provider(EapLocalAuthProvider(
        control_plane_url="http://control-plane.test",
        org="默认组织",
        secret=b"s" * 32,
    ))
    (tmp_path / "index.html").write_text(
        '<!doctype html><html><head><script src="/assets/linggen.js"></script></head>'
        '<body><div id="root">LingGen product login</div></body></html>',
        encoding="utf-8",
    )

    state = web_server.app.state
    keys = ("web_dist", "auth_required", "ui_surface", "bound_host", "bound_port")
    missing = object()
    previous = {key: getattr(state, key, missing) for key in keys}
    state.web_dist = tmp_path
    state.auth_required = True
    state.ui_surface = "dashboard"
    state.bound_host = "dashboard.example.test"
    state.bound_port = 443
    try:
        yield TestClient(web_server.app, base_url="https://dashboard.example.test")
    finally:
        clear_providers()
        for key, value in previous.items():
            if value is missing:
                try:
                    delattr(state, key)
                except AttributeError:
                    pass
            else:
                setattr(state, key, value)


def test_eap_login_serves_product_spa_and_bootstraps_auth(eap_login_client):
    response = eap_login_client.get(
        "/login",
        headers={"X-Forwarded-Prefix": "/linggen"},
    )

    assert response.status_code == 200
    assert "LingGen product login" in response.text
    assert 'src="/linggen/assets/linggen.js"' in response.text
    assert "window.__HERMES_AUTH_REQUIRED__=true" in response.text
    assert "window.__LINGGEN_CONTROL_PLANE_URL__=\"http://127.0.0.1:8000\"" in response.text
    assert "Cache-Control" in response.headers
    assert "no-store" in response.headers["Cache-Control"]
