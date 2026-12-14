"""Run the standalone control plane with uvicorn."""

from __future__ import annotations

import argparse
from pathlib import Path

from .app import create_app
from .config import DEFAULT_DATABASE_PATH, DEFAULT_HOST, DEFAULT_PORT, ControlPlaneConfig


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE_PATH)
    parser.add_argument("--log-level", default="info")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    config = ControlPlaneConfig(
        database_path=args.database,
        host=args.host,
        port=args.port,
    )

    import uvicorn

    uvicorn.run(
        create_app(config),
        host=config.host,
        port=config.port,
        log_level=args.log_level,
    )


if __name__ == "__main__":
    main()
