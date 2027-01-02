"""Provider ``Session.attrs`` reach the SPA that just signed in.

Contract: the password-login JSON response and ``/api/auth/me`` relay a provider's
attrs (e.g. the eap-local provider's control-plane token) to the authenticated
caller, and never leak them to an anonymous request.
"""

from __future__ import annotations

import time

import pytest

from fastapi.testclient import TestClient

from hermes_cli import web_server
from hermes_cli.dashboard_auth import (
    DashboardAuthProvider,
    InvalidCredentialsError,
    Session,
    clear_providers,
    register_provider,
)
from hermes_cli.dashboard_auth.routes import _reset_password_rate_limit


class AttrsPasswordProvider(DashboardAuthProvider):
    """In-test password provider whose sessions carry attrs."""

    name = "attrs-provider"
    display_name = "Attrs Provider"
    supports_password = True

    def __init__(self, *, attrs: dict):
        self._attrs = attrs

    def start_login(self, *, redirect_uri: str):
        raise NotImplementedError

    def complete_login(self, **kwargs):
        raise NotImplementedError

    def complete_password_login(self, *, username: str, password: str) -> Session:
        if username != "admin" or password != "hunter2":
            raise InvalidCredentialsError("bad creds")
        return Session(
            user_id="admin", email="", display_name="admin", org_id="默认组织",
            provider=self.name, expires_at=int(time.time()) + 3600,
            access_token="opaque-access", refresh_token="opaque-refresh",
            attrs=self._attrs,
        )

    def verify_session(self, *, access_token: str):
        if access_token != "opaque-access":
            return None
        return Session(
            user_id="admin", email="", display_name="admin", org_id="默认组织",
            provider=self.name, expires_at=int(time.time()) + 3600,
            access_token=access_token, refresh_token="opaque-refresh",
            attrs=self._attrs,
        )

    def refresh_session(self, *, refresh_token: str) -> Session:
        return self.complete_password_login(username="admin", password="hunter2")

    def revoke_session(self, *, refresh_token: str) -> None:
        return None


@pytest.fixture
def attrs_app():
    clear_providers()
    register_provider(AttrsPasswordProvider(attrs={
        "eap_control_plane_token": "cp-token-xyz",
        "eap_control_plane_expires_at": "1798600000",
    }))
    _reset_password_rate_limit()
    prev_host = getattr(web_server.app.state, "bound_host", None)
    prev_port = getattr(web_server.app.state, "bound_port", None)
    prev_required = getattr(web_server.app.state, "auth_required", None)
    web_server.app.state.bound_host = "fly-app.fly.dev"
    web_server.app.state.bound_port = 443
    web_server.app.state.auth_required = True
    client = TestClient(web_server.app, base_url="https://fly-app.fly.dev")
    yield client
    clear_providers()
    _reset_password_rate_limit()
    web_server.app.state.bound_host = prev_host
    web_server.app.state.bound_port = prev_port
    web_server.app.state.auth_required = prev_required


def test_password_login_response_relayed_attrs(attrs_app):
    resp = attrs_app.post("/auth/password-login", json={
        "provider": "attrs-provider", "username": "admin", "password": "hunter2", "next": "/",
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["eap_control_plane_token"] == "cp-token-xyz"
    assert body["eap_control_plane_expires_at"] == "1798600000"


def test_auth_me_relayed_attrs_to_the_authenticated_caller(attrs_app):
    attrs_app.post("/auth/password-login", json={
        "provider": "attrs-provider", "username": "admin", "password": "hunter2", "next": "/",
    })
    resp = attrs_app.get("/api/auth/me")
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "attrs-provider"
    assert body["eap_control_plane_token"] == "cp-token-xyz"
    assert body["org_id"] == "默认组织"


def test_auth_me_hides_attrs_from_anonymous_requests(attrs_app):
    resp = attrs_app.get("/api/auth/me")
    assert resp.status_code == 401
