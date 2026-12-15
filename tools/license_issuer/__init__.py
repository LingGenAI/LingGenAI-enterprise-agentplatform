"""Vendor-side LingGenAI License issuer (not part of the customer deliverable).

``document`` signs canonical JSON with Ed25519, ``ledger`` keeps the vendor
SQLite issuance ledger, ``cli`` is the operator entry point.
"""

from .document import LicenseDocument, build_document, sign_document, verify_signed_dict
from .ledger import LicenseLedger

__all__ = [
    "LicenseDocument",
    "LicenseLedger",
    "build_document",
    "sign_document",
    "verify_signed_dict",
]
