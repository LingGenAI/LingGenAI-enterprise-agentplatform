"""The packaged desktop icon tree receives the approved product brand layer."""

from pathlib import Path

from PIL import Image

from branding.assets import render_assets
from branding.build_assets import overlay_build_assets


def _write_source(root: Path) -> None:
    source = root / "branding/assets/source-logo.png"
    source.parent.mkdir(parents=True)
    image = Image.new("RGBA", (64, 64), (255, 255, 255, 255))
    for x in range(12, 52):
        for y in range(12, 52):
            image.putpixel((x, y), (20, 110, 240, 255))
    image.save(source, "PNG")


def test_overlay_replaces_upstream_desktop_artifacts_and_is_idempotent(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _write_source(repo)
    render_assets(repo)
    generated = tmp_path / "generated-icons"

    changed = overlay_build_assets(repo, generated)

    assert changed
    assert (generated / "apps/desktop/assets/icon.png").read_bytes() == (
        repo / "apps/desktop/assets/icon.png"
    ).read_bytes()
    assert (generated / "apps/desktop/assets/appx/StoreLogo.png").is_file()
    assert (generated / "apps/desktop/public/linggenai-brand.png").is_file()
    assert not (generated / "branding").exists()
    assert overlay_build_assets(repo, generated) == []
