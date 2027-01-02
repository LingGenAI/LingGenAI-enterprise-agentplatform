"""Render LingGenAI application assets from the approved source images."""

from __future__ import annotations

import argparse
import io
import math
from pathlib import Path

from PIL import Image

PRODUCT_NAME = "LingGen Agent"
REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCE_APP_ICON = REPO_ROOT / "branding/assets/source-app-icon.png"
SOURCE_LOGO = REPO_ROOT / "branding/assets/source-logo.png"
SOURCE_SYMBOL = REPO_ROOT / "branding/assets/source-symbol.png"
GENERATED_DIR = REPO_ROOT / "branding/assets/generated"
DESKTOP_DIR = REPO_ROOT / "apps/desktop"
WEB_DIR = REPO_ROOT / "web"
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
ICNS_SIZES = (16, 32, 64, 128, 256, 512, 1024)
APPX_SCALES = (100, 125, 150, 200, 400)
APPX_TARGET_SIZES = (16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 72, 80, 96, 256)
APPX_LOGOS = {
    "Square44x44Logo": (44, 44),
    "Square150x150Logo": (150, 150),
    "StoreLogo": (50, 50),
    "Wide310x150Logo": (310, 150),
}


def scaled_size(base: int, scale: int) -> int:
    return math.ceil(base * scale / 100 - 1e-9)


def contain(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Return a centered, aspect-preserving copy on a transparent canvas."""
    canvas = Image.new("RGBA", size, (0, 0, 0, 0))
    if size[0] <= 0 or size[1] <= 0:
        raise ValueError("asset dimensions must be positive")
    fitted = image.copy()
    scale = min(size[0] / fitted.width, size[1] / fitted.height)
    fitted = fitted.resize(
        (max(1, round(fitted.width * scale)), max(1, round(fitted.height * scale))),
        Image.Resampling.LANCZOS,
    )
    offset = ((size[0] - fitted.width) // 2, (size[1] - fitted.height) // 2)
    canvas.alpha_composite(fitted, offset)
    return canvas


def app_icon(source: Image.Image, size: int) -> Image.Image:
    """Return the supplied app-icon artwork at the requested square size."""
    if size <= 0:
        raise ValueError("icon size must be positive")
    return source.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)


def mark_image(source: Image.Image) -> Image.Image:
    """Turn the white-backed source mark into a transparent, square mark.

    The approved source is blue artwork on a white plate; the web shell draws
    the mark on arbitrary theme backgrounds, so white becomes transparent and
    the result is centred on a transparent square.
    """
    rgba = source.convert("RGBA")
    pixels = rgba.load()
    width, height = rgba.size
    for y in range(height):
        for x in range(width):
            r, g, b, a = pixels[x, y]
            whiteness = min(r, g, b) / 255
            if whiteness >= 0.92:
                pixels[x, y] = (r, g, b, 0)
            elif whiteness > 0.75:
                pixels[x, y] = (r, g, b, round(a * (1 - (whiteness - 0.75) / 0.17)))
    bbox = rgba.getbbox()
    cropped = rgba.crop(bbox) if bbox else rgba
    side = max(cropped.size)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.alpha_composite(cropped, ((side - cropped.width) // 2, (side - cropped.height) // 2))
    return canvas


def png_bytes(image: Image.Image) -> bytes:
    output = io.BytesIO()
    image.save(output, "PNG", optimize=True)
    return output.getvalue()


def flattened_png(image: Image.Image, background: tuple[int, int, int]) -> bytes:
    """Composite a transparent icon over a solid layer for Icon Composer."""
    canvas = Image.new("RGBA", image.size, (*background, 255))
    canvas.alpha_composite(image.convert("RGBA"))
    return png_bytes(canvas.convert("RGB"))


def ico_bytes(image: Image.Image, sizes: tuple[int, ...] = ICO_SIZES) -> bytes:
    output = io.BytesIO()
    image.save(output, "ICO", sizes=[(size, size) for size in sizes])
    return output.getvalue()


def icns_bytes(image: Image.Image) -> bytes:
    output = io.BytesIO()
    frames = [image.resize((size, size), Image.Resampling.LANCZOS) for size in ICNS_SIZES]
    image.save(output, "ICNS", append_images=frames[1:])
    return output.getvalue()


def appx_targets() -> list[tuple[str, tuple[int, int]]]:
    targets: list[tuple[str, tuple[int, int]]] = []
    for name, (width, height) in APPX_LOGOS.items():
        for scale in APPX_SCALES:
            qualifier = "" if scale == 100 else f".scale-{scale}"
            size = (scaled_size(width, scale), scaled_size(height, scale))
            targets.append((f"{name}{qualifier}.png", size))
    for size in APPX_TARGET_SIZES:
        for suffix in ("", "_altform-unplated", "_altform-lightunplated"):
            targets.append((f"Square44x44Logo.targetsize-{size}{suffix}.png", (size, size)))
    return targets


def generated_assets(app_icon_image: Image.Image, logo_image: Image.Image, symbol_image: Image.Image) -> dict[str, bytes]:
    icon = app_icon_image
    logo = logo_image
    symbol = symbol_image
    assets = {
        "icon.png": png_bytes(icon),
        "icon-mac.png": png_bytes(icon),
        "icon.ico": ico_bytes(icon),
        "icon.icns": icns_bytes(icon),
        "logo-light.png": png_bytes(logo),
        "logo-dark.png": png_bytes(logo),
        "login-hero.png": png_bytes(logo),
        "splash.png": png_bytes(logo),
        "symbol.png": png_bytes(symbol),
        "tray.png": png_bytes(app_icon(icon, 32)),
    }
    for size in (16, 32, 64, 128, 180, 192, 256, 512):
        assets[f"icon-{size}.png"] = png_bytes(app_icon(icon, size))
    assets["symbol-256.png"] = png_bytes(app_icon(symbol, 256))
    return assets


def write_if_changed(path: Path, data: bytes) -> bool:
    if path.is_file() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return True


def asset_outputs(repo_root: Path = REPO_ROOT) -> dict[Path, bytes]:
    """Render every committed application asset from the approved source images."""
    app_icon_path = repo_root / "branding/assets/source-app-icon.png"
    logo_path = repo_root / "branding/assets/source-logo.png"
    symbol_path = repo_root / "branding/assets/source-symbol.png"
    with Image.open(app_icon_path) as opened:
        app_icon_image = opened.convert("RGBA")
    with Image.open(logo_path) as opened:
        logo_image = opened.convert("RGBA")
    with Image.open(symbol_path) as opened:
        symbol_image = opened.convert("RGBA")
    generated = generated_assets(app_icon_image, logo_image, symbol_image)
    outputs: dict[Path, bytes] = {
        repo_root / "branding/assets/generated" / name: data for name, data in generated.items()
    }
    desktop = repo_root / "apps/desktop"
    outputs.update(
        {
            desktop / "assets/icon.png": generated["icon.png"],
            desktop / "assets/icon-dark.png": generated["icon.png"],
            desktop / "assets/icon-mac.png": generated["icon-mac.png"],
            desktop / "assets/icon.ico": generated["icon.ico"],
            desktop / "assets/icon-dark.ico": generated["icon.ico"],
            desktop / "assets/icon.icns": generated["icon.icns"],
            desktop / "assets/icon-dark.icns": generated["icon.icns"],
            desktop / "assets/icon.icon/Assets/art-light.png": flattened_png(
                app_icon_image, (255, 255, 255)
            ),
            desktop / "assets/icon.icon/Assets/art-dark.png": flattened_png(
                app_icon_image, (13, 17, 23)
            ),
            desktop / "assets/icon.icon/Assets/mono.png": flattened_png(
                app_icon_image.convert("L").convert("RGBA"), (255, 255, 255)
            ),
            desktop / "packaging/dmg-volume.icns": generated["icon.icns"],
            desktop / "public/apple-touch-icon.png": generated["icon.png"],
            desktop / "public/linggenai-brand.png": generated["symbol-256.png"],
            desktop / "public/linggenai-login-hero.png": generated["login-hero.png"],
        }
    )
    for name, size in appx_targets():
        image = contain(app_icon_image, size)
        outputs[desktop / "assets/appx" / name] = png_bytes(image)
    web = repo_root / "web"
    outputs.update(
        {
            web / "public/favicon.ico": generated["icon.ico"],
            web / "public/icons/icon-192.png": generated["icon-192.png"],
            web / "public/icons/icon-512.png": generated["icon-512.png"],
            web / "public/linggenai-mark.png": png_bytes(
                contain(mark_image(source), (256, 256))
            ),
        }
    )
    return outputs


def render_assets(repo_root: Path = REPO_ROOT) -> list[Path]:
    outputs = asset_outputs(repo_root)
    changed = [path for path, data in outputs.items() if write_if_changed(path, data)]
    return changed


def verify_assets(repo_root: Path = REPO_ROOT) -> list[str]:
    problems: list[str] = []
    for path, expected in asset_outputs(repo_root).items():
        if not path.is_file():
            problems.append(f"{path}: missing")
            continue
        if path.read_bytes() != expected:
            problems.append(f"{path}: content differs from the approved source")
    return problems


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify existing generated assets")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    args = parser.parse_args()
    if args.check:
        problems = verify_assets(args.root)
        for problem in problems:
            print(problem)
        raise SystemExit(bool(problems))
    changed = render_assets(args.root)
    print(f"LingGenAI assets ready: {len(changed)} file(s) changed")


if __name__ == "__main__":
    main()
