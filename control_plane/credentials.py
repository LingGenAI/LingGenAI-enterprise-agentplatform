"""Enterprise credential pool: encrypted storage and multi-key rotation (R5.6).

Secrets are stored as Fernet ciphertext — the pool never persists or logs a
plaintext provider key; only the last-four ``key_hint`` is kept for reconciliation
with provider-side usage. Rotation picks the least-recently-used active key and
records ``use_count``/``last_used_at`` in the same transaction, so control-plane
metering and the provider's own counters can be reconciled per key.

Since V1.1 B7 the pool has two tiers: a user may register a *personal* provider
key (``user_credentials``, self-service); ``acquire_credential`` checks the
caller's personal keys first and falls back to the org pool.
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from cryptography.fernet import Fernet, InvalidToken

from .resource_grants import granted_resource_ids, restricted_resource_ids


class PoolEmptyError(LookupError):
    """No active credential exists for the requested org/provider pool."""


class CredentialCipher:
    """Fernet wrapper; the key comes from operator configuration, never the DB."""

    def __init__(self, key: str | bytes) -> None:
        self._fernet = Fernet(key)

    @classmethod
    def from_config(cls, key: str | None) -> CredentialCipher:
        if not key:
            raise ValueError("credential_encryption_key is not configured")
        return cls(key)

    def encrypt(self, secret: str) -> str:
        return self._fernet.encrypt(secret.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str) -> str:
        try:
            return self._fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("credential ciphertext cannot be decrypted with this key") from exc


@dataclass(frozen=True, slots=True)
class SelectedCredential:
    """A checked-out key. The plaintext secret lives only in this return value."""

    credential_id: str
    secret: str
    key_hint: str
    provider: str


def add_credential(
    conn: sqlite3.Connection,
    cipher: CredentialCipher,
    *,
    org_id: str,
    provider: str,
    label: str,
    secret: str,
    created_by: str | None = None,
) -> str:
    if not secret:
        raise ValueError("secret must not be empty")
    credential_id = f"cred_{uuid.uuid4().hex}"
    conn.execute(
        """
        INSERT INTO credentials (id, org_id, provider, label, secret_ciphertext, key_hint, created_by)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            credential_id,
            org_id,
            provider,
            label,
            cipher.encrypt(secret),
            secret[-4:],
            created_by,
        ),
    )
    return credential_id


def list_credentials(
    conn: sqlite3.Connection,
    org_id: str,
    *,
    provider: str | None = None,
) -> list[tuple]:
    """Inventory rows without ciphertext: id, label, provider, hint, status, usage."""

    query = """
        SELECT id, label, provider, key_hint, status, use_count, last_used_at
        FROM credentials WHERE org_id = ?
    """
    params: list[str] = [org_id]
    if provider is not None:
        query += " AND provider = ?"
        params.append(provider)
    return conn.execute(query + " ORDER BY created_at, id", params).fetchall()


def set_credential_status(
    conn: sqlite3.Connection,
    credential_id: str,
    status: str,
) -> None:
    if status not in ("active", "disabled"):
        raise ValueError("status must be active or disabled")
    conn.execute(
        "UPDATE credentials SET status = ? WHERE id = ?",
        (status, credential_id),
    )


def acquire_credential(
    conn: sqlite3.Connection,
    cipher: CredentialCipher,
    *,
    org_id: str,
    provider: str,
    user_id: str | None = None,
    now: datetime | None = None,
) -> SelectedCredential:
    """Check out the least-recently-used active key and count the checkout.

    The caller's personal key wins over the org pool: when ``user_id`` has an
    active credential for ``provider`` it serves the request; otherwise the
    checkout falls back to the shared org pool. An org credential that carries
    any resource grant is whitelist-only (V1.1 B8): only granted users/teams may
    check it out; zero grants keeps the shared-pool behavior.
    """

    if user_id:
        row = conn.execute(
            """
            SELECT id, secret_ciphertext, key_hint
            FROM user_credentials
            WHERE user_id = ? AND org_id = ? AND provider = ? AND status = 'active'
            ORDER BY last_used_at IS NULL DESC, last_used_at ASC, use_count ASC, id ASC
            LIMIT 1
            """,
            (user_id, org_id, provider),
        ).fetchone()
        if row is not None:
            moment = (now or datetime.now(UTC)).isoformat()
            conn.execute(
                "UPDATE user_credentials SET use_count = use_count + 1, last_used_at = ? WHERE id = ?",
                (moment, row[0]),
            )
            return SelectedCredential(row[0], cipher.decrypt(row[1]), row[2], provider)
    rows = conn.execute(
        """
        SELECT id, secret_ciphertext, key_hint
        FROM credentials
        WHERE org_id = ? AND provider = ? AND status = 'active'
        ORDER BY last_used_at IS NULL DESC, last_used_at ASC, use_count ASC, id ASC
        """,
        (org_id, provider),
    ).fetchall()
    if rows:
        restricted = restricted_resource_ids(conn, org_id=org_id, resource_type="credential")
        if restricted:
            allowed = (
                granted_resource_ids(
                    conn, org_id=org_id, resource_type="credential", user_id=user_id
                )
                if user_id
                else set()
            )
            rows = [
                candidate
                for candidate in rows
                if candidate[0] not in restricted or candidate[0] in allowed
            ]
    row = rows[0] if rows else None
    if row is None:
        raise PoolEmptyError(f"no active credential for {org_id}/{provider}")
    moment = (now or datetime.now(UTC)).isoformat()
    conn.execute(
        "UPDATE credentials SET use_count = use_count + 1, last_used_at = ? WHERE id = ?",
        (moment, row[0]),
    )
    return SelectedCredential(row[0], cipher.decrypt(row[1]), row[2], provider)


def add_user_credential(
    conn: sqlite3.Connection,
    cipher: CredentialCipher,
    *,
    user_id: str,
    org_id: str,
    provider: str,
    label: str,
    secret: str,
) -> str:
    """Register a personal provider key owned by one user."""

    clean_provider, clean_label = provider.strip(), label.strip()
    if not clean_provider:
        raise ValueError("provider is required")
    if not clean_label:
        raise ValueError("label is required")
    if not secret:
        raise ValueError("secret must not be empty")
    credential_id = f"ucred_{uuid.uuid4().hex}"
    try:
        conn.execute(
            """
            INSERT INTO user_credentials
                (id, user_id, org_id, provider, label, secret_ciphertext, key_hint)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                credential_id,
                user_id,
                org_id,
                clean_provider,
                clean_label,
                cipher.encrypt(secret),
                secret[-4:],
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(
            f"credential label {clean_label!r} already exists for provider {clean_provider!r}"
        ) from exc
    return credential_id


def list_user_credentials(conn: sqlite3.Connection, user_id: str) -> list[tuple]:
    """Personal inventory rows without ciphertext: id, label, provider, hint, status, usage."""

    return conn.execute(
        """
        SELECT id, label, provider, key_hint, status, use_count, last_used_at
        FROM user_credentials WHERE user_id = ?
        ORDER BY created_at, id
        """,
        (user_id,),
    ).fetchall()


def set_user_credential_status(
    conn: sqlite3.Connection,
    *,
    user_id: str,
    credential_id: str,
    status: str,
) -> bool:
    """Enable/disable one of the caller's own keys; someone else's id is a miss."""

    if status not in ("active", "disabled"):
        raise ValueError("status must be active or disabled")
    cursor = conn.execute(
        "UPDATE user_credentials SET status = ? WHERE id = ? AND user_id = ?",
        (status, credential_id, user_id),
    )
    return cursor.rowcount > 0


def pool_usage(conn: sqlite3.Connection, org_id: str) -> list[tuple]:
    """Per-key checkout counts for reconciliation against provider usage."""

    return conn.execute(
        """
        SELECT id, provider, label, key_hint, use_count, last_used_at
        FROM credentials WHERE org_id = ? ORDER BY provider, label
        """,
        (org_id,),
    ).fetchall()


__all__ = [
    "CredentialCipher",
    "PoolEmptyError",
    "SelectedCredential",
    "acquire_credential",
    "add_credential",
    "add_user_credential",
    "list_credentials",
    "list_user_credentials",
    "pool_usage",
    "set_credential_status",
    "set_user_credential_status",
]
