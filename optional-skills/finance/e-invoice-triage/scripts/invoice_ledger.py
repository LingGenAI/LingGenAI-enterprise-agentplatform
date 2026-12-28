#!/usr/bin/env python3
"""电子发票报销台账（标准库实现，金额用 Decimal）。

用法示例：
    python3 invoice_ledger.py add --ledger 发票台账.csv --number 24312000000123456789 \\
        --date 2026-12-01 --seller "某某科技有限公司" --amount 100.00 --tax 13.00 --file 发票1.pdf
    python3 invoice_ledger.py list --ledger 发票台账.csv
    python3 invoice_ledger.py summary --ledger 发票台账.csv

查重键：发票号码（同号即重复，无论文件名是否相同）。
列：发票号码, 开票日期, 销售方, 金额, 税额, 价税合计, 文件
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

FIELDS = ["发票号码", "开票日期", "销售方", "金额", "税额", "价税合计", "文件"]


def _money(value: str) -> Decimal:
    try:
        return Decimal(value.strip().replace(",", ""))
    except (InvalidOperation, AttributeError) as exc:
        raise SystemExit(f"金额格式不对: {value!r}") from exc


def _load(ledger: Path) -> list[dict]:
    if not ledger.exists():
        return []
    with ledger.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    for row in rows:
        row["_amount"] = _money(row["金额"])
        row["_tax"] = _money(row["税额"])
        row["_total"] = _money(row["价税合计"])
    return rows


def _save(ledger: Path, rows: list[dict]) -> None:
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in FIELDS})


def cmd_add(args) -> int:
    ledger = Path(args.ledger)
    rows = _load(ledger)
    number = args.number.strip()
    if any(r["发票号码"] == number for r in rows):
        print(f"重复发票号码：{number}（已在台账中，未添加）", file=sys.stderr)
        return 2
    amount, tax = _money(args.amount), _money(args.tax)
    total = amount + tax if args.total is None else _money(args.total)
    rows.append({
        "发票号码": number, "开票日期": args.date, "销售方": args.seller,
        "金额": f"{amount:.2f}", "税额": f"{tax:.2f}", "价税合计": f"{total:.2f}", "文件": args.file,
        "_amount": amount, "_tax": tax, "_total": total,
    })
    _save(ledger, rows)
    print(f"已记入 {number}：价税合计 {total:.2f}（共 {len(rows)} 张）")
    return 0


def cmd_list(args) -> int:
    for row in _load(Path(args.ledger)):
        print(f"{row['发票号码']}  {row['开票日期']}  {row['销售方']}  {row['价税合计']}  {row['文件']}")
    return 0


def cmd_summary(args) -> int:
    rows = _load(Path(args.ledger))
    seen = defaultdict(int)
    for row in rows:
        seen[row["发票号码"]] += 1
    dupes = sorted(n for n, c in seen.items() if c > 1)

    by_seller: dict[str, Decimal] = defaultdict(Decimal)
    by_month: dict[str, Decimal] = defaultdict(Decimal)
    for row in rows:
        by_seller[row["销售方"]] += row["_total"]
        by_month[row["开票日期"][:7]] += row["_total"]

    print(f"发票张数: {len(rows)}")
    print(f"价税合计总额: {sum((r['_total'] for r in rows), Decimal('0')):.2f}")
    print(f"其中税额合计: {sum((r['_tax'] for r in rows), Decimal('0')):.2f}")
    print("按销售方:")
    for seller, total in sorted(by_seller.items(), key=lambda kv: -kv[1]):
        print(f"  {seller}\t{total:.2f}")
    print("按月份:")
    for month, total in sorted(by_month.items()):
        print(f"  {month}\t{total:.2f}")
    if dupes:
        print("重复发票号码: " + ", ".join(dupes))
    else:
        print("重复发票号码: 无")
    return 1 if dupes else 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="电子发票报销台账")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("add", help="登记一张发票（按发票号码查重）")
    s.add_argument("--ledger", required=True)
    s.add_argument("--number", required=True, help="发票号码")
    s.add_argument("--date", required=True, help="开票日期 YYYY-MM-DD")
    s.add_argument("--seller", required=True)
    s.add_argument("--amount", required=True, help="不含税金额")
    s.add_argument("--tax", required=True, help="税额")
    s.add_argument("--total", default=None, help="价税合计（缺省 = 金额 + 税额）")
    s.add_argument("--file", default="", help="发票文件名")

    s = sub.add_parser("list", help="列出全部记录")
    s.add_argument("--ledger", required=True)

    s = sub.add_parser("summary", help="按销售方/月份汇总并列出重复")
    s.add_argument("--ledger", required=True)

    a = p.parse_args(argv)
    if a.cmd == "add":
        return cmd_add(a)
    if a.cmd == "list":
        return cmd_list(a)
    return cmd_summary(a)


if __name__ == "__main__":
    sys.exit(main())
