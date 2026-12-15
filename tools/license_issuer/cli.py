"""Vendor CLI: init keys, issue signed licenses, verify, ledger stats/export.

Not shipped to customers (D9). The private key never leaves the vendor host.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives import serialization

from .document import build_document, sign_document, verify_signed_dict
from .ledger import LicenseLedger


def _write_private_key(path: Path, key: Ed25519PrivateKey) -> None:
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    os.chmod(path, 0o600)


def _public_pem(key: Ed25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )


def _load_private(path: str) -> Ed25519PrivateKey:
    key = serialization.load_pem_private_key(Path(path).read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("not an Ed25519 private key")
    return key


def _load_public(path: str) -> Ed25519PublicKey:
    key = serialization.load_pem_public_key(Path(path).read_bytes())
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("not an Ed25519 public key")
    return key


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="license-issuer", description="LingGenAI License 签发与台账")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="生成厂商 Ed25519 密钥对")
    init.add_argument("--out-dir", required=True)

    issue = sub.add_parser("issue", help="签发许可并登记台账")
    issue.add_argument("--key", required=True, help="厂商私钥 PEM")
    issue.add_argument("--ledger", required=True, help="台账 SQLite 路径")
    issue.add_argument("--customer", required=True)
    issue.add_argument("--seats", type=int, required=True)
    issue.add_argument("--edition", default="standard")
    issue.add_argument("--days", type=int, default=365, help="有效天数")
    issue.add_argument("--out", required=True, help="许可 JSON 输出路径")

    verify = sub.add_parser("verify", help="离线验签")
    verify.add_argument("--public-key", required=True)
    verify.add_argument("--file", required=True)

    stats = sub.add_parser("stats", help="按客户统计签发数量与席位")
    stats.add_argument("--ledger", required=True)

    export = sub.add_parser("export", help="导出台账 CSV")
    export.add_argument("--ledger", required=True)
    export.add_argument("--out", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "init":
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        key = Ed25519PrivateKey.generate()
        _write_private_key(out_dir / "issuer-private.pem", key)
        (out_dir / "issuer-public.pem").write_bytes(_public_pem(key))
        print(f"密钥对已生成：{out_dir}")
        return 0

    if args.command == "issue":
        document = build_document(
            customer=args.customer, seats=args.seats, edition=args.edition, validity_days=args.days
        )
        signed = sign_document(document, _load_private(args.key))
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(signed, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        LicenseLedger(args.ledger).record(
            document, signature=signed["signature"], file_path=str(out)
        )
        print(f"已签发 {document.serial_no}（{document.customer}，{document.seats} 席位，至 {document.expires_at}）")
        return 0

    if args.command == "verify":
        data = json.loads(Path(args.file).read_text(encoding="utf-8-sig"))
        document = verify_signed_dict(data, _load_public(args.public_key))
        print(json.dumps(document.payload(), ensure_ascii=False, indent=2))
        print("验签通过")
        return 0

    if args.command == "stats":
        rows = LicenseLedger(args.ledger).stats_by_customer()
        print("customer,license_count,total_seats")
        for customer, count, seats in rows:
            print(f"{customer},{count},{seats}")
        return 0

    if args.command == "export":
        out = Path(args.out)
        out.write_text(LicenseLedger(args.ledger).export_csv(), encoding="utf-8")
        print(f"台账已导出：{out}")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
