"""Enterprise credential pool: encrypted storage and multi-key rotation (R5.6).

Secrets are stored as Fernet ciphertext — the pool never persists or logs a
plaintext provider key; only the last-four ``key_hint`` is kept for reconciliation
with provider-side usage. Rotation picks the least-recently-used active key and
records ``use_count``/``last_used_at`` in the same transaction, so control-plane
metering and the provider's own counters can be reconciled per key.
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from cryptography.fernet import Fernet, InvalidToken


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
) -> str:
    if not secret:
        raise ValueError("secret must not be empty")
    credential_id = f"cred_{uuid.uuid4().hex}"
    conn.execute(
        """
        INSERT INTO credentials (id, org_id, provider, label, secret_ciphertext, key_hint)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            credential_id,
            org_id,
            provider,
            label,
            cipher.encrypt(secret),
            secret[-4:],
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
    now: datetime | None = None,
) -> SelectedCredential:
    """Check out the least-recently-used active key and count the checkout."""

    row = conn.execute(
        """
        SELECT id, secret_ciphertext, key_hint
        FROM credentials
        WHERE org_id = ? AND provider = ? AND status = 'active'
        ORDER BY last_used_at IS NULL DESC, last_used_at ASC, use_count ASC, id ASC
        LIMIT 1
        """,
        (org_id, provider),
    ).fetchone()
    if row is None:
        raise PoolEmptyError(f"no active credential for {org_id}/{provider}")
    moment = (now or datetime.now(UTC)).isoformat()
    conn.execute(
        "UPDATE credentials SET use_count = use_count + 1, last_used_at = ? WHERE id = ?",
        (moment, row[0]),
    )
    return SelectedCredential(row[0], cipher.decrypt(row[1]), row[2], provider)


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
    "list_credentials",
    "pool_usage",
    "set_credential_status",
]
