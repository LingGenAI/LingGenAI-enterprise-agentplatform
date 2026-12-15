"""Generate the PWA install QR code (SVG) for mobile distribution (R11.6).

Usage: python3 scripts/make_install_qr.py --url https://eap.example.com/chat --out install-qr.svg
SVG output needs no imaging dependency; the URL is operator-supplied, never invented.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import qrcode
from qrcode.image.svg import SvgPathImage


def make_qr_svg(url: str) -> str:
    if not url.startswith(("https://", "http://")):
        raise ValueError("url must be http(s)")
    image = qrcode.make(url, image_factory=SvgPathImage, box_size=12)
    return image.to_string(encoding="unicode")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="用户台安装地址，如 https://eap.example.com/chat")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    svg = make_qr_svg(args.url)
    args.out.write_text(svg, encoding="utf-8")
    print(f"ok: install QR written to {args.out}")


if __name__ == "__main__":
    main()
