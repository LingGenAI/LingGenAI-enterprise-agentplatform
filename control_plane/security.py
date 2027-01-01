"""Password hashing and token digests for the control plane (R4.5).

Passwords use a dedicated slow hash (scrypt) with a per-password random salt.
Session tokens are random bearer values; only their SHA-256 digest is stored.
Neither plaintext passwords nor tokens are ever logged or persisted.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_KEY_LENGTH = 32


def hash_password(password: str) -> str:
    """Return ``scrypt$N$r$p$salt$digest`` with both parts base64-encoded."""

    if not password:
        raise ValueError("password must not be empty")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_KEY_LENGTH,
    )
    encode = lambda raw: base64.b64encode(raw).decode("ascii")
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${encode(salt)}${encode(digest)}"


def verify_password(password: str, stored: str | None) -> bool:
    """Constant-time check; malformed or missing hashes simply fail."""

    if not stored or not password:
        return False
    try:
        algorithm, n, r, p, salt, digest = stored.split("$")
        if algorithm != "scrypt":
            return False
        candidate = hashlib.scrypt(
            password.encode("utf-8"),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(base64.b64decode(digest)),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, base64.b64decode(digest))


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


#: W30 local-password baseline. An EMPTY password is fine (an SSO-only user);
#: the policy only speaks when a password exists at all.
MIN_PASSWORD_LENGTH = 10


def validate_password_strength(password: str | None) -> str | None:
    """None when the password clears the baseline, else the refusal reason.

    Checked at the EXTERNAL entry (the user-create API); internal callers
    (seed scripts, admin tooling) are trusted and bypass it.
    """

    if not password:
        return None  # SSO-only user: no local secret to judge
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"password must be at least {MIN_PASSWORD_LENGTH} characters"
    if not any(char.isalpha() for char in password) or not any(
        char.isdigit() for char in password
    ):
        return "password must contain both letters and digits"
    return None


__all__ = [
    "MIN_PASSWORD_LENGTH",
    "hash_password",
    "new_session_token",
    "token_digest",
    "validate_password_strength",
    "verify_password",
]
