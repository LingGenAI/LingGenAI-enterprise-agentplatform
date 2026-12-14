"""User/Profile lifecycle and the single adapter into Hermes profile internals.

Write methods use the caller's SQLite transaction. Filesystem and gateway side
effects cannot participate in that transaction, so callers must not catch and
suppress failures before committing. Every enterprise user receives a named
profile whose id is derived from the immutable user id, never from a reusable
username.
"""

from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path

from hermes_cli.gateway_multiplex_served import notify_multiplexer_profiles_changed
from hermes_cli.profile_provision import ProfileCreateRequest, provision_profile
from hermes_cli.profiles import (
    get_profile_dir,
    normalize_profile_name,
    parked_marker_path,
    profile_exists,
    profile_is_parked,
)

from .rbac import create_user


class HermesProfileAdapter:
    """Control-plane boundary around Hermes' isolated profile implementation."""

    @staticmethod
    def canonical_name(profile_id: str) -> str:
        return normalize_profile_name(profile_id)

    @staticmethod
    def create(profile_id: str) -> Path:
        """Create an empty, independently owned profile with no shell alias.

        Goes through the single provisioning entry point; credentials are never
        mirrored from the launch profile into an enterprise user's island.
        """

        result = provision_profile(
            ProfileCreateRequest(
                name=profile_id,
                alias=False,
                no_skills=True,
                mirror_credentials=False,
            )
        )
        return result.path

    @staticmethod
    def path(profile_id: str) -> Path:
        return get_profile_dir(profile_id)

    @staticmethod
    def exists(profile_id: str) -> bool:
        return profile_exists(profile_id)

    @staticmethod
    def is_frozen(profile_id: str) -> bool:
        return profile_is_parked(get_profile_dir(profile_id))

    @classmethod
    def freeze(cls, profile_id: str) -> None:
        """Park a live profile so the host gateway drops its execution routes."""

        path = cls._live_profile_path(profile_id)
        parked_marker_path(path).touch()
        notify_multiplexer_profiles_changed(profile_id)

    @classmethod
    def resume(cls, profile_id: str) -> None:
        """Unpark a live profile and ask the host gateway to serve it again."""

        path = cls._live_profile_path(profile_id)
        parked_marker_path(path).unlink(missing_ok=True)
        notify_multiplexer_profiles_changed(profile_id)

    @staticmethod
    def _live_profile_path(profile_id: str) -> Path:
        if not profile_exists(profile_id):
            raise FileNotFoundError(f"Profile {profile_id!r} does not exist")
        return get_profile_dir(profile_id)


class ProfileLifecycle:
    """Coordinate control-plane user state with one Hermes Profile per user."""

    def __init__(self, adapter: HermesProfileAdapter | None = None) -> None:
        self._adapter = adapter or HermesProfileAdapter()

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


__all__ = ["HermesProfileAdapter", "ProfileLifecycle"]
