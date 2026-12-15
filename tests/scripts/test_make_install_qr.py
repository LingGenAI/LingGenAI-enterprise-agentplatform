"""Install QR generation (R11.6)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.make_install_qr import main, make_qr_svg


def test_qr_svg_contains_vector_paths(tmp_path: Path) -> None:
    svg = make_qr_svg("https://eap.example.com/chat")
    assert svg.lstrip().startswith("<svg")
    assert "<svg" in svg and "path" in svg

    out = tmp_path / "install-qr.svg"
    assert main(["--url", "https://eap.example.com/chat", "--out", str(out)]) is None
    assert out.read_text(encoding="utf-8") == svg


def test_qr_rejects_non_http_urls() -> None:
    with pytest.raises(ValueError, match="http"):
        make_qr_svg("javascript:alert(1)")
    with pytest.raises(ValueError):
        make_qr_svg("not-a-url")
