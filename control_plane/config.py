"""Validated configuration for the standalone control-plane service."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

PRODUCT_NAME = "LingGen Agent"
VERSION = "0.22.0"
DEFAULT_DATABASE_PATH = Path("control_plane.db")
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
DEFAULT_SESSION_TTL_SECONDS = 8 * 3600
DEFAULT_LOGIN_LOCKOUT_THRESHOLD = 5
DEFAULT_LOGIN_LOCKOUT_WINDOW_SECONDS = 900
DEFAULT_PASSWORD_MIN_LENGTH = 12
DEFAULT_TRIAL_DAYS = 14
DEFAULT_TRIAL_SWEEP_INTERVAL_SECONDS = 3600
DEFAULT_AGENT_INACTIVE_WARN_DAYS = 30
DEFAULT_AGENT_INACTIVE_SUSPEND_DAYS = 90
DEFAULT_AGENT_SWEEP_INTERVAL_SECONDS = 3600


def _parse_origins(raw: str) -> tuple[str, ...]:
    """Split a comma-separated origin allowlist; each entry is a bare http(s) origin.

    Paths, queries and trailing slashes are rejected so a mis-scoped entry can never
    silently widen browser access to the whole origin.
    """

    origins: list[str] = []
    for piece in raw.split(","):
        candidate = piece.strip()
        if not candidate:
            continue
        parts = urlsplit(candidate)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError(f"allowed origin must be an http(s) origin: {candidate!r}")
        if parts.path not in ("", "/") or parts.query or parts.fragment:
            raise ValueError(f"allowed origin must not carry a path: {candidate!r}")
        origins.append(f"{parts.scheme}://{parts.netloc}")
    return tuple(dict.fromkeys(origins))


@dataclass(frozen=True, slots=True)
class OIDCConfig:
    """One enterprise IdP. Endpoints are explicit so no network discovery runs.

    ``role_map`` maps an IdP group value to a control-plane role name (built-in
    or org-local custom). Users whose groups match nothing get ``default_role``.
    """

    issuer: str
    client_id: str
    client_secret: str
    redirect_uri: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    scopes: tuple[str, ...] = ("openid", "profile", "email")
    org_claim: str = "org_id"
    groups_claim: str = "groups"
    username_claim: str = "preferred_username"
    role_map: dict[str, str] = field(default_factory=dict)
    default_role: str = "user"

    def __post_init__(self) -> None:
        for name in (
            "issuer",
            "client_id",
            "client_secret",
            "redirect_uri",
            "authorization_endpoint",
            "token_endpoint",
            "jwks_uri",
        ):
            if not str(getattr(self, name)).strip():
                raise ValueError(f"oidc.{name} must not be empty")
        for name in ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri"):
            if not str(getattr(self, name)).startswith("https://"):
                raise ValueError(f"oidc.{name} must use https")
        if "openid" not in self.scopes:
            raise ValueError("oidc.scopes must include openid")


@dataclass(frozen=True, slots=True)
class LDAPConfig:
    """Enterprise directory (LDAP/AD) for bind-based login. Endpoints are explicit.

    Two lookup modes: ``user_dn_template`` (direct bind, e.g.
    ``uid={username},ou=people,dc=example,dc=com`` or
    ``{username}@corp.example.com``) or search-then-bind using a service account
    (``bind_dn``/``bind_password`` searching ``base_dn`` for an equality match on
    ``user_attribute``). ``role_map`` maps a directory group value (e.g. the full
    ``memberOf`` DN) to a control-plane role name; users whose groups match
    nothing get ``default_role``. JIT-provisioned users land in ``default_org``
    (an existing, active organization name).
    """

    url: str
    base_dn: str
    bind_dn: str = ""
    bind_password: str = ""
    user_dn_template: str = ""
    user_attribute: str = "uid"
    group_attribute: str = "memberOf"
    role_map: dict[str, str] = field(default_factory=dict)
    default_role: str = "user"
    default_org: str = ""
    ca_cert_path: str = ""
    timeout_seconds: float = 5.0

    def __post_init__(self) -> None:
        parts = urlsplit(self.url)
        if parts.scheme not in ("ldap", "ldaps") or not parts.hostname:
            raise ValueError("ldap.url must be ldap:// or ldaps:// with a host")
        if not self.base_dn.strip():
            raise ValueError("ldap.base_dn must not be empty")
        if not self.user_attribute.strip():
            raise ValueError("ldap.user_attribute must not be empty")
        if self.user_dn_template:
            if "{username}" not in self.user_dn_template:
                raise ValueError("ldap.user_dn_template must contain {username}")
        elif not self.bind_dn.strip():
            raise ValueError(
                "ldap.bind_dn is required unless user_dn_template is set"
            )
        if self.timeout_seconds <= 0:
            raise ValueError("ldap.timeout_seconds must be positive")


@dataclass(frozen=True, slots=True)
class ControlPlaneConfig:
    """Runtime settings with no dependency on Hermes state or directories."""

    database_path: str | Path = DEFAULT_DATABASE_PATH
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    local_login_enabled: bool = True
    session_ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS
    oidc: OIDCConfig | None = None
    ldap: LDAPConfig | None = None
    credential_encryption_key: str | None = None
    license_public_key_path: str | None = None
    login_lockout_threshold: int = DEFAULT_LOGIN_LOCKOUT_THRESHOLD
    login_lockout_window_seconds: int = DEFAULT_LOGIN_LOCKOUT_WINDOW_SECONDS
    password_min_length: int = DEFAULT_PASSWORD_MIN_LENGTH
    allowed_origins: tuple[str, ...] = ()
    metrics_enabled: bool = True
    trial_days: int = DEFAULT_TRIAL_DAYS
    trial_sweep_interval_seconds: int = DEFAULT_TRIAL_SWEEP_INTERVAL_SECONDS
    trial_registration_enabled: bool = True
    agent_inactive_warn_days: int = DEFAULT_AGENT_INACTIVE_WARN_DAYS
    agent_inactive_suspend_days: int = DEFAULT_AGENT_INACTIVE_SUSPEND_DAYS
    agent_sweep_interval_seconds: int = DEFAULT_AGENT_SWEEP_INTERVAL_SECONDS

    def __post_init__(self) -> None:
        if not str(self.database_path).strip():
            raise ValueError("database_path must not be empty")
        if not isinstance(self.host, str) or not self.host.strip():
            raise ValueError("host must not be empty")
        if isinstance(self.port, bool) or not isinstance(self.port, int):
            raise ValueError("port must be an integer")
        if not 1 <= self.port <= 65535:
            raise ValueError("port must be between 1 and 65535")
        if isinstance(self.session_ttl_seconds, bool) or not isinstance(
            self.session_ttl_seconds, int
        ):
            raise ValueError("session_ttl_seconds must be an integer")
        if self.session_ttl_seconds <= 0:
            raise ValueError("session_ttl_seconds must be positive")
        if self.credential_encryption_key is not None and not self.credential_encryption_key.strip():
            raise ValueError("credential_encryption_key must not be empty when set")
        for name in (
            "trial_days",
            "trial_sweep_interval_seconds",
            "agent_inactive_warn_days",
            "agent_inactive_suspend_days",
            "agent_sweep_interval_seconds",
            "login_lockout_threshold",
            "login_lockout_window_seconds",
            "password_min_length",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an integer")
            if value < 0:
                raise ValueError(f"{name} must not be negative")
        if self.login_lockout_threshold and self.login_lockout_window_seconds <= 0:
            raise ValueError(
                "login_lockout_window_seconds must be positive when lockout is enabled"
            )
        if self.password_min_length < 8:
            raise ValueError("password_min_length must be at least 8")
        for name in ("trial_days", "trial_sweep_interval_seconds"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an integer")
            if value <= 0:
                raise ValueError(f"{name} must be positive")

        object.__setattr__(self, "database_path", Path(self.database_path))
        object.__setattr__(self, "host", self.host.strip())

    @classmethod
    def from_env(cls) -> ControlPlaneConfig:
        """Container/deployment settings from EAP_* environment variables.

        Secrets (credential key, OIDC client secret) only ever arrive via the
        environment; nothing here is written to logs or config files.
        """

        oidc = None
        if os.environ.get("EAP_OIDC_ISSUER"):
            role_map = json.loads(os.environ.get("EAP_OIDC_ROLE_MAP", "{}"))
            oidc = OIDCConfig(
                issuer=os.environ["EAP_OIDC_ISSUER"],
                client_id=os.environ.get("EAP_OIDC_CLIENT_ID", ""),
                client_secret=os.environ.get("EAP_OIDC_CLIENT_SECRET", ""),
                redirect_uri=os.environ.get("EAP_OIDC_REDIRECT_URI", ""),
                authorization_endpoint=os.environ.get("EAP_OIDC_AUTHORIZATION_ENDPOINT", ""),
                token_endpoint=os.environ.get("EAP_OIDC_TOKEN_ENDPOINT", ""),
                jwks_uri=os.environ.get("EAP_OIDC_JWKS_URI", ""),
                role_map=role_map,
            )
        ldap = None
        if os.environ.get("EAP_LDAP_URL"):
            ldap = LDAPConfig(
                url=os.environ["EAP_LDAP_URL"],
                base_dn=os.environ.get("EAP_LDAP_BASE_DN", ""),
                bind_dn=os.environ.get("EAP_LDAP_BIND_DN", ""),
                bind_password=os.environ.get("EAP_LDAP_BIND_PASSWORD", ""),
                user_dn_template=os.environ.get("EAP_LDAP_USER_DN_TEMPLATE", ""),
                user_attribute=os.environ.get("EAP_LDAP_USER_ATTRIBUTE", "uid"),
                group_attribute=os.environ.get("EAP_LDAP_GROUP_ATTRIBUTE", "memberOf"),
                role_map=json.loads(os.environ.get("EAP_LDAP_ROLE_MAP") or "{}"),
                default_role=os.environ.get("EAP_LDAP_DEFAULT_ROLE", "user"),
                default_org=os.environ.get("EAP_LDAP_DEFAULT_ORG", ""),
                ca_cert_path=os.environ.get("EAP_LDAP_CA_CERT_PATH", ""),
                timeout_seconds=float(os.environ.get("EAP_LDAP_TIMEOUT_SECONDS", "5")),
            )
        return cls(
            database_path=os.environ.get("EAP_DATABASE_PATH", DEFAULT_DATABASE_PATH),
            host=os.environ.get("EAP_HOST", DEFAULT_HOST),
            port=int(os.environ.get("EAP_PORT", DEFAULT_PORT)),
            local_login_enabled=os.environ.get("EAP_LOCAL_LOGIN_ENABLED", "true").lower()
            not in ("0", "false", "no"),
            session_ttl_seconds=int(
                os.environ.get("EAP_SESSION_TTL_SECONDS", DEFAULT_SESSION_TTL_SECONDS)
            ),
            oidc=oidc,
            ldap=ldap,
            credential_encryption_key=os.environ.get("EAP_CREDENTIAL_ENCRYPTION_KEY"),
            license_public_key_path=os.environ.get("EAP_LICENSE_PUBLIC_KEY_PATH"),
            login_lockout_threshold=int(
                os.environ.get("EAP_LOGIN_LOCKOUT_THRESHOLD", DEFAULT_LOGIN_LOCKOUT_THRESHOLD)
            ),
            login_lockout_window_seconds=int(
                os.environ.get(
                    "EAP_LOGIN_LOCKOUT_WINDOW_SECONDS", DEFAULT_LOGIN_LOCKOUT_WINDOW_SECONDS
                )
            ),
            password_min_length=int(
                os.environ.get("EAP_PASSWORD_MIN_LENGTH", DEFAULT_PASSWORD_MIN_LENGTH)
            ),
            allowed_origins=_parse_origins(os.environ.get("EAP_ALLOWED_ORIGINS", "")),
            metrics_enabled=os.environ.get("EAP_METRICS_ENABLED", "true").lower()
            not in ("0", "false", "no"),
            trial_days=int(os.environ.get("EAP_TRIAL_DAYS", DEFAULT_TRIAL_DAYS)),
            trial_sweep_interval_seconds=int(
                os.environ.get(
                    "EAP_TRIAL_SWEEP_INTERVAL_SECONDS", DEFAULT_TRIAL_SWEEP_INTERVAL_SECONDS
                )
            ),
            trial_registration_enabled=os.environ.get(
                "EAP_TRIAL_REGISTRATION_ENABLED", "true"
            ).lower()
            not in ("0", "false", "no"),
            agent_inactive_warn_days=int(
                os.environ.get(
                    "EAP_AGENT_INACTIVE_WARN_DAYS", DEFAULT_AGENT_INACTIVE_WARN_DAYS
                )
            ),
            agent_inactive_suspend_days=int(
                os.environ.get(
                    "EAP_AGENT_INACTIVE_SUSPEND_DAYS",
                    DEFAULT_AGENT_INACTIVE_SUSPEND_DAYS,
                )
            ),
            agent_sweep_interval_seconds=int(
                os.environ.get(
                    "EAP_AGENT_SWEEP_INTERVAL_SECONDS",
                    DEFAULT_AGENT_SWEEP_INTERVAL_SECONDS,
                )
            ),
        )


__all__ = [
    "DEFAULT_AGENT_INACTIVE_SUSPEND_DAYS",
    "DEFAULT_AGENT_INACTIVE_WARN_DAYS",
    "DEFAULT_AGENT_SWEEP_INTERVAL_SECONDS",
    "DEFAULT_DATABASE_PATH",
    "DEFAULT_TRIAL_DAYS",
    "DEFAULT_TRIAL_SWEEP_INTERVAL_SECONDS",
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "DEFAULT_SESSION_TTL_SECONDS",
    "DEFAULT_TRIAL_DAYS",
    "DEFAULT_TRIAL_SWEEP_INTERVAL_SECONDS",
    "PRODUCT_NAME",
    "VERSION",
    "ControlPlaneConfig",
    "LDAPConfig",
    "OIDCConfig",
    "_parse_origins",
]
