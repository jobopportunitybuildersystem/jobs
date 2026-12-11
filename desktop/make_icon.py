# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draw the app icon from the dashboard's pixel computer (art/pixel_monitor.py).

Two versions: 128 px and up show the computer as on the dashboard; 16-64 px show the same
computer with only "JOBS" filling its screen, so the name stays readable when small.
The repo keeps no binary images: CI runs this.

Usage (from desktop/):
    python make_icon.py                          # build/icon-src.png (big) and build/icon-small-src.png
    npx tauri icon build/icon-src.png -o src-tauri/icons
    python make_icon.py --small src-tauri/icons  # 32, 48 and 64 px PNGs and the .ico's small sizes
"""
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "art"))
from pixel_monitor import icon_big, icon_small  # noqa: E402

W, H, CELL, SIZE = 70, 68, 14, 1024  # 70x68 pixels x 14 = 980x952, centred; every pixel stays sharp
SMALL = [16, 24, 32, 48, 64]         # these sizes use the "JOBS" version
ICO_BIG = [128, 256]


def master(px: dict) -> Image.Image:
    small = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    for (x, y), colour in px.items():
        if colour and 0 <= x < W and 0 <= y < H:
            small.putpixel((x, y), tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5)) + (255,))
    big = small.resize((W * CELL, H * CELL), Image.NEAREST)
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    img.paste(big, ((SIZE - big.width) // 2, (SIZE - big.height) // 2))
    return img


def main() -> None:
    build = Path(__file__).parent / "build"
    build.mkdir(exist_ok=True)
    if len(sys.argv) == 3 and sys.argv[1] == "--small":
        icons = Path(sys.argv[2])
        small, big = Image.open(build / "icon-small-src.png"), Image.open(build / "icon-src.png")
        for s in (32, 48, 64):  # Linux installs each listed PNG at its own size
            small.resize((s, s), Image.LANCZOS).save(icons / f"{s}x{s}.png")
        frames = [small.resize((s, s), Image.LANCZOS) for s in SMALL] + [big.resize((s, s), Image.LANCZOS) for s in ICO_BIG]
        frames[-1].save(icons / "icon.ico", sizes=[(s, s) for s in SMALL + ICO_BIG], append_images=frames[:-1])
        print(f"Small icons written to {icons}")
        return
    master(icon_big()).save(build / "icon-src.png")
    master(icon_small()).save(build / "icon-small-src.png")
    print(f"Icon sources written to {build}")


if __name__ == "__main__":
    main()
