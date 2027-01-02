"""TOTP two-step verification (RFC 6238): secrets, codes and enrollment storage (V1.1 B4).

Second factor for local and LDAP logins. Per-user state lives in ``user_totp``:
the shared secret is Fernet-encrypted with the operator key
(``EAP_CREDENTIAL_ENCRYPTION_KEY``) — the database never holds it in plaintext.
Enrollment is two-phase (``pending`` → ``active`` only after a valid code), and
an active enrollment requires a fresh code on every login: the matched 30-second
step is recorded and any code at or before it is rejected, so a captured code
cannot be replayed.

Pure standard library (hmac/hashlib/base64), SHA-1, 6 digits, 30 s step, ±1
step skew for clock drift (RFC 6238 §5.2 default).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import sqlite3
import time
from dataclasses import dataclass
from urllib.parse import quote, urlencode

from .credentials import CredentialCipher

TOTP_DIGITS = 6
TOTP_PERIOD = 30
TOTP_SKEW_STEPS = 1
TOTP_SECRET_BYTES = 20
ISSUER = "LingGen"
STATUSES = ("pending", "active")


class TotpError(ValueError):
    """Enrollment/verification rule violation (mapped to 400/409 by the API)."""


@dataclass(frozen=True, slots=True)
class TotpRecord:
    user_id: str
    org_id: str
    status: str
    last_used_step: int
    confirmed_at: str | None


# --- codes ---------------------------------------------------------------------


def generate_secret() -> str:
    """A fresh 160-bit base32 secret (no padding)."""

    return base64.b32encode(secrets.token_bytes(TOTP_SECRET_BYTES)).decode("ascii").rstrip("=")


def _decode_secret(secret: str) -> bytes:
    normalized = secret.strip().replace(" ", "").upper()
    normalized += "=" * (-len(normalized) % 8)
    return base64.b32decode(normalized, casefold=False)


def _code_for_step(secret: str, step: int) -> str:
    digest = hmac.new(
        _decode_secret(secret), step.to_bytes(8, "big"), hashlib.sha1
    ).digest()
    offset = digest[-1] & 0x0F
    binary = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return f"{binary % 10**TOTP_DIGITS:0{TOTP_DIGITS}d}"


def totp_code(secret: str, *, at: float | None = None) -> str:
    """The code for the step containing ``at`` (defaults to now)."""

    moment = time.time() if at is None else at
    return _code_for_step(secret, int(moment // TOTP_PERIOD))


def matching_step(secret: str, code: str, *, at: float | None = None) -> int | None:
    """The time step whose code equals ``code`` within ±skew, else None."""

    candidate = (code or "").strip().replace(" ", "")
    if len(candidate) != TOTP_DIGITS or not candidate.isdigit():
        return None
    moment = time.time() if at is None else at
    base_step = int(moment // TOTP_PERIOD)
    for delta in range(-TOTP_SKEW_STEPS, TOTP_SKEW_STEPS + 1):
        step = base_step + delta
        if hmac.compare_digest(_code_for_step(secret, step), candidate):
            return step
    return None


def otpauth_uri(secret: str, *, account: str, issuer: str = ISSUER) -> str:
    """The provisioning URI authenticator apps read (usually rendered as a QR code)."""

    label = quote(f"{issuer}:{account}", safe="")
    query = urlencode(
        {
            "secret": secret,
            "issuer": issuer,
            "algorithm": "SHA1",
            "digits": TOTP_DIGITS,
            "period": TOTP_PERIOD,
        }
    )
    return f"otpauth://totp/{label}?{query}"


# --- storage (caller owns the transaction) ----------------------------------


def totp_status(conn: sqlite3.Connection, user_id: str) -> TotpRecord | None:
    row = conn.execute(
        "SELECT user_id, org_id, status, last_used_step, confirmed_at FROM user_totp WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    if row is None:
        return None
    return TotpRecord(
        user_id=row[0], org_id=row[1], status=row[2], last_used_step=row[3], confirmed_at=row[4]
    )


def begin_enrollment(
    conn: sqlite3.Connection, *, cipher: CredentialCipher, org_id: str, user_id: str
) -> str:
    """Create or replace a *pending* enrollment; returns the base32 secret once."""

    current = totp_status(conn, user_id)
    if current is not None and current.status == "active":
        raise TotpError("TOTP is already enabled; disable it before enrolling again")
    secret = generate_secret()
    conn.execute(
        """
        INSERT INTO user_totp (user_id, org_id, secret_ciphertext, status, last_used_step)
        VALUES (?, ?, ?, 'pending', 0)
        ON CONFLICT(user_id) DO UPDATE SET
            secret_ciphertext = excluded.secret_ciphertext,
            status = 'pending',
            last_used_step = 0,
            created_at = CURRENT_TIMESTAMP,
            confirmed_at = NULL
        """,
        (user_id, org_id, cipher.encrypt(secret)),
    )
    return secret


def confirm_enrollment(
    conn: sqlite3.Connection,
    *,
    cipher: CredentialCipher,
    user_id: str,
    code: str,
    now: float | None = None,
) -> bool:
    """Activate a pending enrollment when ``code`` matches its secret."""

    row = conn.execute(
        "SELECT secret_ciphertext, status FROM user_totp WHERE user_id = ?", (user_id,)
    ).fetchone()
    if row is None or row[1] != "pending":
        return False
    secret = cipher.decrypt(row[0])
    step = matching_step(secret, code, at=now)
    if step is None:
        return False
    cursor = conn.execute(
        """
        UPDATE user_totp
        SET status = 'active', last_used_step = ?, confirmed_at = CURRENT_TIMESTAMP
        WHERE user_id = ? AND status = 'pending'
        """,
        (step, user_id),
    )
    return cursor.rowcount > 0


def verify_code(
    conn: sqlite3.Connection,
    *,
    cipher: CredentialCipher,
    user_id: str,
    code: str,
    now: float | None = None,
) -> bool:
    """Verify a code against an *active* enrollment, rejecting consumed steps."""

    row = conn.execute(
        "SELECT secret_ciphertext, status, last_used_step FROM user_totp WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    if row is None or row[1] != "active":
        return False
    secret = cipher.decrypt(row[0])
    step = matching_step(secret, code, at=now)
    if step is None or step <= row[2]:
        return False
    cursor = conn.execute(
        "UPDATE user_totp SET last_used_step = ? WHERE user_id = ? AND status = 'active' AND last_used_step < ?",
        (step, user_id, step),
    )
    return cursor.rowcount > 0


def disable(
    conn: sqlite3.Connection,
    *,
    cipher: CredentialCipher,
    user_id: str,
    code: str,
    now: float | None = None,
) -> bool:
    """Turn TOTP off after proving possession with a valid code."""

    if not verify_code(conn, cipher=cipher, user_id=user_id, code=code, now=now):
        return False
    conn.execute("DELETE FROM user_totp WHERE user_id = ?", (user_id,))
    return True


__all__ = [
    "ISSUER",
    "TOTP_DIGITS",
    "TOTP_PERIOD",
    "TOTP_SKEW_STEPS",
    "TotpError",
    "TotpRecord",
    "begin_enrollment",
    "confirm_enrollment",
    "disable",
    "generate_secret",
    "matching_step",
    "otpauth_uri",
    "totp_code",
    "totp_status",
    "verify_code",
]
