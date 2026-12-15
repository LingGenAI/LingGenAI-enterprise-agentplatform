"""License document signing: canonical JSON + Ed25519 (D6, R8.1).

The signed payload is every field except ``signature`` itself, serialized with
sorted keys and compact separators. Verification needs only the vendor public
key, so customers can validate fully offline.
"""

from __future__ import annotations

import base64
import json
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.exceptions import InvalidSignature

SIGNATURE_FIELD = "signature"


@dataclass(frozen=True, slots=True)
class LicenseDocument:
    serial_no: str
    customer: str
    seats: int
    edition: str
    issued_at: str
    expires_at: str

    def payload(self) -> dict:
        return asdict(self)

    def canonical_bytes(self) -> bytes:
        return json.dumps(self.payload(), sort_keys=True, separators=(",", ":")).encode("utf-8")

    def to_file_dict(self, signature: bytes) -> dict:
        return {**self.payload(), SIGNATURE_FIELD: base64.b64encode(signature).decode("ascii")}


def new_serial_no(today: date | None = None) -> str:
    day = today or datetime.now(UTC).date()
    return f"LG-{day.strftime('%Y%m%d')}-{uuid.uuid4().hex[:8].upper()}"


def build_document(
    *,
    customer: str,
    seats: int,
    edition: str = "standard",
    validity_days: int = 365,
    today: date | None = None,
) -> LicenseDocument:
    if not customer.strip():
        raise ValueError("customer must not be empty")
    if isinstance(seats, bool) or seats <= 0:
        raise ValueError("seats must be a positive integer")
    if validity_days <= 0:
        raise ValueError("validity_days must be positive")
    start = today or datetime.now(UTC).date()
    return LicenseDocument(
        serial_no=new_serial_no(start),
        customer=customer.strip(),
        seats=seats,
        edition=edition,
        issued_at=start.isoformat(),
        expires_at=(start + timedelta(days=validity_days)).isoformat(),
    )


def sign_document(document: LicenseDocument, private_key: Ed25519PrivateKey) -> dict:
    return document.to_file_dict(private_key.sign(document.canonical_bytes()))


def read_signed_dict(data: dict) -> tuple[LicenseDocument, bytes]:
    fields = {key: value for key, value in data.items() if key != SIGNATURE_FIELD}
    document = LicenseDocument(**fields)
    return document, base64.b64decode(data[SIGNATURE_FIELD])


def verify_signed_dict(data: dict, public_key: Ed25519PublicKey) -> LicenseDocument:
    """Return the document when the signature is valid; raise otherwise."""

    document, signature = read_signed_dict(data)
    try:
        public_key.verify(signature, document.canonical_bytes())
    except InvalidSignature as exc:
        raise ValueError("license signature is invalid") from exc
    return document


__all__ = [
    "LicenseDocument",
    "build_document",
    "new_serial_no",
    "read_signed_dict",
    "sign_document",
    "verify_signed_dict",
]
