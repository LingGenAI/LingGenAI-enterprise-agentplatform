"""Behavior contracts for LingGenAI brand asset generation."""

from pathlib import Path

from PIL import Image

from branding.assets import ICO_SIZES, appx_targets, render_assets, verify_assets


def make_source(root: Path) -> None:
    source = root / "branding/assets/source-logo.png"
    source.parent.mkdir(parents=True)
    image = Image.new("RGBA", (96, 96), (255, 255, 255, 255))
    for x in range(20, 76):
        for y in range(20, 76):
            if abs(x - 48) + abs(y - 48) < 28:
                image.putpixel((x, y), (20, 110, 240, 255))
    image.save(source, "PNG")


def test_render_assets_produces_desktop_containers_and_replay_is_clean(tmp_path):
    make_source(tmp_path)

    changed = render_assets(tmp_path)

    assert changed
    assert verify_assets(tmp_path) == []
    with Image.open(tmp_path / "apps/desktop/assets/icon.png") as icon:
        assert icon.size == (1024, 1024)
        assert icon.convert("RGBA").getpixel((0, 0))[3] == 0
    with Image.open(tmp_path / "apps/desktop/assets/icon.ico") as ico:
        assert sorted(size[0] for size in ico.ico.sizes()) == list(ICO_SIZES)
    assert (tmp_path / "apps/desktop/assets/icon.icns").stat().st_size > 0
    assert (tmp_path / "apps/desktop/public/linggenai-brand.png").is_file()
    assert (tmp_path / "apps/desktop/packaging/dmg-volume.icns").is_file()
    for name in ("art-light.png", "art-dark.png", "mono.png"):
        with Image.open(tmp_path / "apps/desktop/assets/icon.icon/Assets" / name) as layer:
            assert layer.mode == "RGB"
            assert layer.size == (1024, 1024)
    assert render_assets(tmp_path) == []


def test_every_windows_asset_has_its_declared_pixel_dimensions(tmp_path):
    make_source(tmp_path)
    render_assets(tmp_path)

    for name, expected in appx_targets():
        with Image.open(tmp_path / "apps/desktop/assets/appx" / name) as image:
            assert image.size == expected, name
            assert image.format == "PNG", name
