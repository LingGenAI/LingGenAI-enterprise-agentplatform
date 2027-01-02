"""EapLocalAuthProvider — sign the dashboard in with an enterprise control-plane account.

Bridges the dashboard's own sign-in gate to the control plane's ``POST /auth/local/login``
(org + username + password), so employees see ONE sign-in form at the dashboard (the
upstream gate) instead of the upstream gate plus the user console's own page. On success
the provider mints the dashboard's stateless HMAC session (same shape as the bundled
``basic`` provider) and attaches the control-plane session token to the login response and
``/api/auth/me`` via ``Session.attrs`` — the user console adopts it from there, so its
``/usage`` and quota pages can call the control plane without a second sign-in.

Config: ``dashboard.eap_local.{control_plane_url,org,secret,session_ttl_seconds}`` or the
``HERMES_DASHBOARD_EAP_LOCAL_*`` env vars (env wins). Unconfigured (no control_plane_url)
the provider declines registration, leaving plain Hermes untouched. Credentials are never
stored: only the control-plane token rides the signed session claims, and a changed
control-plane token ends the adopted session on the next refresh.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import sys
import time
from pathlib import Path
from typing import Optional

from hermes_cli.dashboard_auth import (
    DashboardAuthProvider, InvalidCredentialsError, LoginStart, ProviderError, RefreshExpiredError, Session)
from hermes_constants import get_hermes_home, hermes_home_key
from plugins.dashboard_auth._shared import (
    NonInteractiveMixin, SkipRegistration, load_config_section, process_fallback_secret, process_unsaved_revocations,
    register_provider, resolve_env_or_cfg)
from utils import atomic_json_write, read_json_or_empty

logger = logging.getLogger(__name__)
_TAG = "dashboard-auth-eap-local"

# The middleware transparently refreshes via the 30-day refresh token when the
# access token lapses, so the TTL controls refresh frequency, not login length.
_DEFAULT_TTL_SECONDS = 12 * 60 * 60
_REFRESH_TTL_SECONDS = 30 * 24 * 60 * 60

# HMAC-SHA256 digest appended to signed tokens as a fixed-length suffix.
_SIG_LEN = hashlib.sha256().digest_size

_REVOKED_PATH = Path("dashboard_auth") / "eap-local-revoked-sessions.json"

# Claim keys the signed session carries; ``eap_token`` is the control-plane session
# token, ``eap_token_exp`` its unix expiry, ``org`` the login's organization.
_CP_LOGIN_TIMEOUT = 10.0

LAST_SKIP_REASON: str = ""


# ---- Token signing (stateless HMAC-signed blobs, same shape as basic) ----

def _sign(payload: dict, secret: bytes) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode()
    sig = hmac.new(secret, raw, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(raw + sig).decode()


def _unsign(token: str, secret: bytes, kind: str) -> Optional[dict]:
    """Return the payload if the signature is valid, ``kind`` matches and it is
    unexpired; ``None`` otherwise (including on any decode error)."""
    try:
        blob = base64.urlsafe_b64decode(token.encode())
        if len(blob) <= _SIG_LEN:
            return None
        raw, sig = blob[:-_SIG_LEN], blob[-_SIG_LEN:]
        expected = hmac.new(secret, raw, hashlib.sha256).digest()
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(raw)
    except Exception:
        return None
    if payload.get("kind") != kind or payload.get("exp", 0) <= int(time.time()):
        return None
    return payload


# ---- Provider ----

class EapLocalAuthProvider(NonInteractiveMixin, DashboardAuthProvider):
    """Control-plane account provider with stateless HMAC-signed dashboard sessions."""

    name = "eap-local"
    display_name = "企业账号（LingGen）"
    supports_password = True
    single_account = False  # every control-plane user can sign in
    refresh_reuse_detection = False
    _NOT_INTERACTIVE = "EapLocalAuthProvider is password-only; use complete_password_login."
    _NO_START_LOGIN = (
        "EapLocalAuthProvider is password-only; there is no OAuth redirect flow. "
        "The login page POSTs to /auth/password-login instead.")

    def __init__(self, *, control_plane_url: str, org: str, secret: bytes,
                 ttl_seconds: int = _DEFAULT_TTL_SECONDS) -> None:
        if not control_plane_url:
            raise ValueError("control_plane_url must be non-empty")
        if not org:
            raise ValueError("org must be non-empty")
        if len(secret) < 16:
            raise ValueError("secret must be at least 16 bytes")
        self._control_plane_url = control_plane_url.rstrip("/")
        self._org = org
        binding = b"\0".join((b"hermes-dashboard-eap-local-session", control_plane_url.encode(), org.encode()))
        self._secret = hmac.new(secret, binding, hashlib.sha256).digest()
        self._ttl = max(60, int(ttl_seconds))
        self._revoked_path = get_hermes_home() / _REVOKED_PATH
        self._revoked: dict[str, int] = {}
        self._unsaved_revoked = process_unsaved_revocations(hermes_home_key())

    # ---- password login ----------------------------------------------------

    def complete_password_login(self, *, username: str, password: str) -> Session:
        import httpx

        body = {"org": self._org, "username": username, "password": password}
        try:
            response = httpx.post(
                f"{self._control_plane_url}/auth/local/login", json=body,
                timeout=_CP_LOGIN_TIMEOUT, headers={"Accept": "application/json"})
        except httpx.HTTPError as exc:
            raise ProviderError(f"control plane unreachable: {exc}") from exc
        if response.status_code in (401, 403, 422):
            raise InvalidCredentialsError("invalid organization, username or password")
        if response.status_code != 200:
            raise ProviderError(f"control plane returned {response.status_code}")
        data = response.json()
        token = str(data.get("token", ""))
        if not token:
            raise InvalidCredentialsError("control plane login returned no token")
        expires = self._parse_expiry(data.get("expires_at"))
        user_id = str(data.get("user_id") or username)
        return self._mint_session(user_id, token, expires)

    def complete_password_login_for_org(self, *, org: str, username: str, password: str) -> Session:
        """Validate the organization supplied by the product login form."""
        if org != self._org:
            raise InvalidCredentialsError("invalid organization, username or password")
        return self.complete_password_login(username=username, password=password)

    @staticmethod
    def _parse_expiry(raw) -> int:
        """Unix seconds from the control plane's ``expires_at`` (unix int or ISO text);
        a best-effort 8h fallback when the value is unusable."""
        try:
            return int(raw)
        except (TypeError, ValueError):
            pass
        try:
            from datetime import datetime, timezone
            text = str(raw or "").strip()
            if text:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return int(parsed.timestamp())
        except ValueError:
            pass
        return int(time.time()) + 8 * 3600

    # ---- session lifecycle -------------------------------------------------

    def verify_session(self, *, access_token: str) -> Optional[Session]:
        payload = _unsign(access_token, self._secret, "access")
        if payload is None or self._is_revoked(payload):
            return None
        return self._session(
            str(payload.get("sub", "")), str(payload.get("org", "")),
            str(payload.get("eap_token", "")), int(payload.get("eap_token_exp", 0) or 0),
            int(payload["exp"]), access_token, "")

    def refresh_session(self, *, refresh_token: str) -> Session:
        if not refresh_token:
            raise RefreshExpiredError("no refresh token present in session")
        payload = _unsign(refresh_token, self._secret, "refresh")
        if payload is None or self._is_revoked(payload):
            raise RefreshExpiredError("refresh token expired or invalid")
        return self._mint_session(
            str(payload.get("sub", "")), str(payload.get("eap_token", "")),
            int(payload.get("eap_token_exp", 0) or 0), str(payload.get("org", "")),
            str(payload["sid"]))

    def revoke_session(self, *, refresh_token: str) -> None:
        # Ends this login and every token renewed from it (they share its ``sid``); other
        # logins stay. Must not raise: a failed write still revokes in this process.
        self._revoke(_unsign(refresh_token, self._secret, "refresh") if refresh_token else None)

    def revoke_access_session(self, *, access_token: str) -> None:
        self._revoke(_unsign(access_token, self._secret, "access") if access_token else None)

    # ---- internals ---------------------------------------------------------

    def _revoke(self, payload: Optional[dict]) -> None:
        if payload is None or not payload.get("sid"):
            return
        now = int(time.time())
        self._load_revoked()
        self._revoked = {sid: exp for sid, exp in self._revoked.items() if exp > now}
        self._revoked[str(payload["sid"])] = now + max(self._ttl, _REFRESH_TTL_SECONDS)
        snapshot = dict(self._revoked)
        try:
            atomic_json_write(self._revoked_path, snapshot, mode=0o600)
        except OSError as exc:
            self._unsaved_revoked.record(snapshot, now)
            logger.warning("%s: could not persist the revoked session (%s); "
                           "it stays revoked until this process exits", _TAG, exc)
        else:
            self._unsaved_revoked.discard_persisted(snapshot)

    def _load_revoked(self) -> None:
        stored = read_json_or_empty(self._revoked_path)
        self._revoked.update({str(k): v for k, v in stored.items() if isinstance(v, int)})
        for sid, exp in self._unsaved_revoked.snapshot(int(time.time())).items():
            if exp > self._revoked.get(sid, 0):
                self._revoked[sid] = exp

    def _is_revoked(self, payload: dict) -> bool:
        sid = payload.get("sid")
        if not sid:
            return True
        self._load_revoked()
        return self._revoked.get(str(sid), 0) > int(time.time())

    def _mint_session(self, user_id: str, eap_token: str, eap_token_exp: int,
                      org: str = "", sid: str = "") -> Session:
        now = int(time.time())
        exp = now + self._ttl
        jti = secrets.token_urlsafe(16)
        sid = sid or secrets.token_urlsafe(16)
        claims = {"sub": user_id, "jti": jti, "sid": sid, "org": org or self._org,
                  "eap_token": eap_token, "eap_token_exp": eap_token_exp}
        return self._session(
            user_id, org or self._org, eap_token, eap_token_exp, exp,
            _sign({**claims, "kind": "access", "exp": exp}, self._secret),
            _sign({**claims, "kind": "refresh", "exp": now + _REFRESH_TTL_SECONDS}, self._secret))

    def _session(self, user_id: str, org: str, eap_token: str, eap_token_exp: int,
                 exp: int, access_token: str, refresh_token: str) -> Session:
        return Session(
            user_id=user_id, email="", display_name=user_id, org_id=org, provider=self.name,
            expires_at=exp, access_token=access_token, refresh_token=refresh_token,
            attrs={"eap_control_plane_token": eap_token,
                   "eap_control_plane_expires_at": str(eap_token_exp)})


# ---- Plugin entry point ----

def _load_config_section_eap() -> dict:
    return load_config_section(logger, _TAG, "dashboard", "eap_local")


def _settings() -> dict:
    """Resolve EapLocalAuthProvider kwargs from env/config; raises ``SkipRegistration``."""
    section = _load_config_section_eap()

    def setting(env_name: str, cfg_key: str) -> str:
        return resolve_env_or_cfg(env_name, section.get(cfg_key, ""))

    control_plane_url = setting("HERMES_DASHBOARD_EAP_LOCAL_CONTROL_PLANE_URL", "control_plane_url")
    if not control_plane_url:
        raise SkipRegistration(
            "dashboard.eap_local.control_plane_url is not set (and "
            "HERMES_DASHBOARD_EAP_LOCAL_CONTROL_PLANE_URL is empty); the enterprise "
            "control-plane sign-in stays off.")
    org = setting("HERMES_DASHBOARD_EAP_LOCAL_ORG", "org") or "默认组织"
    ttl_raw = setting("HERMES_DASHBOARD_EAP_LOCAL_TTL_SECONDS", "session_ttl_seconds")
    try:
        ttl = int(ttl_raw) if ttl_raw else _DEFAULT_TTL_SECONDS
    except ValueError:
        ttl = _DEFAULT_TTL_SECONDS

    raw_secret = resolve_env_or_cfg("HERMES_DASHBOARD_EAP_LOCAL_SECRET", section.get("secret", ""))
    if not raw_secret:
        logger.info(
            "%s: no 'secret' configured; generating a random per-process signing key. "
            "Sessions will not survive a restart or span multiple workers. Set "
            "dashboard.eap_local.secret (or HERMES_DASHBOARD_EAP_LOCAL_SECRET) for stable sessions.",
            _TAG)
        secret = process_fallback_secret(hermes_home_key())
    else:
        secret = raw_secret.encode("utf-8")
    return {"control_plane_url": control_plane_url, "org": org, "secret": secret, "ttl_seconds": ttl}


def register(ctx) -> None:
    """Register ``EapLocalAuthProvider`` when a control-plane URL is configured."""
    global LAST_SKIP_REASON
    LAST_SKIP_REASON = ""
    kwargs, LAST_SKIP_REASON = register_provider(ctx, logger, _TAG, EapLocalAuthProvider, _settings)
    if kwargs is not None:
        logger.info("%s: registered control-plane account provider (org=%s, url=%s)",
                    _TAG, kwargs["org"], kwargs["control_plane_url"])
