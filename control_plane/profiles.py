"""User/Profile lifecycle and the single adapter into Hermes profile internals.

Write methods use the caller's SQLite transaction. Filesystem and gateway side
effects cannot participate in that transaction, so callers must not catch and
suppress failures before committing. Every enterprise user receives a named
profile whose id is derived from the immutable user id, never from a reusable
username.

Two deployment shapes share this module:

- the full product (control plane embedded next to the gateway) uses
  ``HermesProfileAdapter`` against ``hermes_cli``'s profile implementation;
- the slim enterprise-server image ships no Hermes runtime, so
  ``RegistryProfileAdapter`` keeps the user↔profile registry working while the
  directories and gateway routes live with the client runtimes. Session
  revocation — the actual lock — is SQL done here, never adapter magic.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import types
import uuid
from pathlib import Path

from .rbac import create_user

logger = logging.getLogger(__name__)


def _load_hermes_profile_api() -> types.SimpleNamespace | None:
    """Import Hermes' profile entry points once, or None outside the full tree."""

    try:
        from hermes_cli.gateway_multiplex_served import (
            notify_multiplexer_profiles_changed,
        )
        from hermes_cli.profile_provision import ProfileCreateRequest, provision_profile
        from hermes_cli.profiles import (
            get_profile_dir,
            normalize_profile_name,
            parked_marker_path,
            profile_exists,
            profile_is_parked,
        )
    except ImportError:
        return None
    return types.SimpleNamespace(
        notify_multiplexer_profiles_changed=notify_multiplexer_profiles_changed,
        profile_create_request=ProfileCreateRequest,
        provision_profile=provision_profile,
        get_profile_dir=get_profile_dir,
        normalize_profile_name=normalize_profile_name,
        parked_marker_path=parked_marker_path,
        profile_exists=profile_exists,
        profile_is_parked=profile_is_parked,
    )


_HERMES_PROFILE_API = _load_hermes_profile_api()


def _ensure_isolated_hermes_home(profile_id: str) -> None:
    """Refuse to create a profile in the shared default ~/.hermes home.

    LingGen's own entry points all set HERMES_HOME (Electron gateway, deploy/serve_local.py,
    tests/conftest.py sandbox). A console/test/dev process running without it would otherwise
    fabricate ``user_<uuid>`` profiles inside a foreign Hermes install (2026-12-27: 182 strays
    landed in the primary Hermes home and slowed its gateway startup).
    """
    raw = os.environ.get("HERMES_HOME", "").strip()
    if not raw:
        raise RuntimeError(
            "LingGen profile provisioning needs an explicit HERMES_HOME; refusing to create "
            f"{profile_id!r} in the shared default Hermes home (~/.hermes)."
        )
    try:
        home = Path(raw).expanduser().resolve()
        # HOME-anchored on purpose: a test that redirects Path.home() to its tmp tree still
        # compares against the real shell home, so a sandboxed HERMES_HOME never trips this.
        shared = Path(os.path.expanduser("~/.hermes")).resolve()  # health: allow HX001 -- the guard's job is to refuse exactly the shared default home
    except OSError:
        return
    if home == shared:
        raise RuntimeError(
            f"HERMES_HOME={raw!r} is the shared Hermes home; LingGen must not provision "
            f"{profile_id!r} there. Point HERMES_HOME at ~/.linggen-agent instead."
        )


class HermesProfileAdapter:
    """Control-plane boundary around Hermes' isolated profile implementation."""

    @staticmethod
    def canonical_name(profile_id: str) -> str:
        assert _HERMES_PROFILE_API is not None
        return _HERMES_PROFILE_API.normalize_profile_name(profile_id)

    @staticmethod
    def create(profile_id: str) -> Path:
        """Create an empty, independently owned profile with no shell alias.

        Goes through the single provisioning entry point; credentials are never
        mirrored from the launch profile into an enterprise user's island.
        """

        assert _HERMES_PROFILE_API is not None
        _ensure_isolated_hermes_home(profile_id)
        result = _HERMES_PROFILE_API.provision_profile(
            _HERMES_PROFILE_API.profile_create_request(
                name=profile_id,
                alias=False,
                no_skills=True,
                mirror_credentials=False,
            )
        )
        return result.path

    @staticmethod
    def path(profile_id: str) -> Path:
        assert _HERMES_PROFILE_API is not None
        return _HERMES_PROFILE_API.get_profile_dir(profile_id)

    @staticmethod
    def exists(profile_id: str) -> bool:
        assert _HERMES_PROFILE_API is not None
        return _HERMES_PROFILE_API.profile_exists(profile_id)

    @staticmethod
    def is_frozen(profile_id: str) -> bool:
        assert _HERMES_PROFILE_API is not None
        return _HERMES_PROFILE_API.profile_is_parked(
            _HERMES_PROFILE_API.get_profile_dir(profile_id)
        )

    @classmethod
    def freeze(cls, profile_id: str) -> None:
        """Park a live profile so the host gateway drops its execution routes."""

        path = cls._live_profile_path(profile_id)
        _HERMES_PROFILE_API.parked_marker_path(path).touch()
        _HERMES_PROFILE_API.notify_multiplexer_profiles_changed(profile_id)

    @classmethod
    def resume(cls, profile_id: str) -> None:
        """Unpark a live profile and ask the host gateway to serve it again."""

        path = cls._live_profile_path(profile_id)
        _HERMES_PROFILE_API.parked_marker_path(path).unlink(missing_ok=True)
        _HERMES_PROFILE_API.notify_multiplexer_profiles_changed(profile_id)

    @classmethod
    def _live_profile_path(cls, profile_id: str) -> Path:
        assert _HERMES_PROFILE_API is not None
        if not _HERMES_PROFILE_API.profile_exists(profile_id):
            raise FileNotFoundError(f"Profile {profile_id!r} does not exist")
        return _HERMES_PROFILE_API.get_profile_dir(profile_id)


class RegistryProfileAdapter:
    """Filesystem-free adapter for the slim enterprise-server image.

    The server owns the user↔profile registry rows; profile directories and
    gateway routes belong to the client runtimes (server-hosted runtimes are a
    V2 concern). Provisions and parks are logged no-ops; the security-relevant
    work — revoking sessions, flipping the user status — happens in
    ProfileLifecycle's SQL either way.
    """

    @staticmethod
    def canonical_name(profile_id: str) -> str:
        cleaned = "".join(
            char if char.isalnum() or char in "-_" else "_" for char in profile_id.lower()
        ).strip("_")
        return cleaned or "profile"

    @staticmethod
    def create(profile_id: str) -> Path | None:
        logger.debug("registry-mode provisioning for %s (no server filesystem)", profile_id)
        return None

    @staticmethod
    def path(profile_id: str) -> Path:
        raise RuntimeError(
            "the enterprise server image hosts no profile filesystem; "
            "profiles live with the client runtimes"
        )

    @staticmethod
    def exists(profile_id: str) -> bool:
        return False

    @staticmethod
    def is_frozen(profile_id: str) -> bool:
        return False

    @staticmethod
    def freeze(profile_id: str) -> None:
        logger.debug("registry-mode freeze for %s (sessions revoked by SQL)", profile_id)

    @staticmethod
    def resume(profile_id: str) -> None:
        logger.debug("registry-mode resume for %s", profile_id)


def default_profile_adapter() -> HermesProfileAdapter | RegistryProfileAdapter:
    """Pick the adapter for this deployment: full tree when importable."""

    if _HERMES_PROFILE_API is None:
        return RegistryProfileAdapter()
    return HermesProfileAdapter()


class ProfileLifecycle:
    """Coordinate control-plane user state with one Hermes Profile per user."""

    def __init__(
        self,
        adapter: HermesProfileAdapter | RegistryProfileAdapter | None = None,
    ) -> None:
        self._adapter = adapter or default_profile_adapter()

    def provision_user(
        self,
        conn: sqlite3.Connection,
        org_id: str,
        username: str,
        *,
        team_id: str | None = None,
        subject: str | None = None,
        password_hash: str | None = None,
    ) -> str:
        """Create a user and its fresh Profile in one caller-owned transaction."""

        organization = conn.execute(
            "SELECT status FROM organizations WHERE id = ?",
            (org_id,),
        ).fetchone()
        if organization is None or organization[0] != "active":
            raise ValueError("organization must exist and be active")
        user_id = f"user_{uuid.uuid4().hex}"
        create_user(
            conn,
            org_id,
            username,
            team_id=team_id,
            subject=subject,
            password_hash=password_hash,
            profile_id=user_id,
            user_id=user_id,
        )
        self._adapter.create(user_id)
        return user_id

    def ensure_profile(self, conn: sqlite3.Connection, user_id: str) -> str:
        """Guarantee the user owns its derived Profile, creating it if missing.

        Used when an existing directory user (created without a Profile) first
        arrives through SSO JIT.
        """

        user = conn.execute(
            "SELECT profile_id, status FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if user is None:
            raise ValueError("user must exist")
        if user[0] is not None:
            return user[0]
        self._adapter.create(user_id)
        conn.execute(
            "UPDATE users SET profile_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (user_id, user_id),
        )
        if user[1] != "active":
            self._adapter.freeze(user_id)
        return user_id

    def bind_profile(
        self,
        conn: sqlite3.Connection,
        user_id: str,
        profile_id: str,
    ) -> None:
        """Bind an existing, otherwise unused named Profile to a user."""

        profile_id = self._adapter.canonical_name(profile_id)
        if profile_id == "default":
            raise ValueError("the shared default profile cannot be bound to a user")
        if not self._adapter.exists(profile_id):
            raise ValueError("profile must exist before it can be bound")
        user = conn.execute(
            "SELECT status FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if user is None:
            raise ValueError("user must exist")
        owner = conn.execute(
            "SELECT id FROM users WHERE profile_id = ? AND id != ?",
            (profile_id, user_id),
        ).fetchone()
        if owner is not None:
            raise ValueError("profile is already bound to another user")
        conn.execute(
            """
            UPDATE users
            SET profile_id = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (profile_id, user_id),
        )
        if user[0] != "active":
            self._adapter.freeze(profile_id)

    def freeze_user(
        self,
        conn: sqlite3.Connection,
        user_id: str,
        *,
        removed: bool = False,
    ) -> None:
        """Revoke sessions and close the Profile's execution entry immediately."""

        user = conn.execute(
            "SELECT profile_id FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if user is None:
            raise ValueError("user must exist")
        if user[0] is not None:
            self._adapter.freeze(user[0])
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.execute(
            """
            UPDATE users
            SET status = ?, team_id = CASE WHEN ? THEN NULL ELSE team_id END,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            ("removed" if removed else "disabled", int(removed), user_id),
        )

    def resume_user(self, conn: sqlite3.Connection, user_id: str) -> None:
        """Re-enable a disabled user and reopen its own Profile's routes."""

        user = conn.execute(
            "SELECT status, profile_id FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if user is None:
            raise ValueError("user must exist")
        if user[0] == "removed":
            raise ValueError("removed users cannot be resumed")
        if user[1] is not None:
            self._adapter.resume(user[1])
        conn.execute(
            """
            UPDATE users
            SET status = 'active', updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (user_id,),
        )


__all__ = [
    "HermesProfileAdapter",
    "ProfileLifecycle",
    "RegistryProfileAdapter",
    "default_profile_adapter",
]
