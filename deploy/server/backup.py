#!/usr/bin/env python3
"""Consistent hot backup for the LingGenAI enterprise server SQLite database.

Uses SQLite's online backup API so a running control plane (WAL mode included)
never blocks or tears: readers keep reading, the backup is a single atomic
snapshot, and the result is integrity-checked before it is trusted. Old copies
are pruned to --keep (default 7). Exit status is non-zero on any failure, so a
cron/systemd timer can alert on it.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path


def backup(database: Path, out_dir: Path, *, keep: int = 7, stamp: str | None = None) -> dict:
    """Snapshot *database* into *out_dir*; returns the written file's facts."""

    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"control-plane-{stamp or time.strftime('%Y%m%d-%H%M%S')}.db"
    source = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        destination = sqlite3.connect(target)
        try:
            source.backup(destination)
        finally:
            destination.close()
    finally:
        source.close()

    check = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
    try:
        result = str(check.execute("PRAGMA quick_check").fetchone()[0])
    finally:
        check.close()
    if result != "ok":
        target.unlink(missing_ok=True)
        raise RuntimeError(f"backup failed integrity check: {result}")

    if keep > 0:
        stale = sorted(out_dir.glob("control-plane-*.db"))[:-keep]
        for old in stale:
            old.unlink()
    return {"path": str(target), "bytes": target.stat().st_size, "integrity": result}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="path to control_plane.db")
    parser.add_argument("out_dir", type=Path, help="backup directory")
    parser.add_argument("--keep", type=int, default=7, help="copies to retain (0 = keep all)")
    args = parser.parse_args(argv)
    if not args.database.is_file():
        parser.error(f"database not found: {args.database}")
    print(json.dumps(backup(args.database, args.out_dir, keep=args.keep), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
