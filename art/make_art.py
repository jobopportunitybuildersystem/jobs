# SPDX-License-Identifier: AGPL-3.0-or-later
"""Writes the pixel-art SVGs the app shows into core/jobs_core/ui/img/.

Run from the repo root after changing art/pixel_monitor.py:  python art/make_art.py
"""

from pathlib import Path

from pixel_monitor import computer_svg, mini, rects

out = Path(__file__).resolve().parent.parent / "core" / "jobs_core" / "ui" / "img"
out.mkdir(parents=True, exist_ok=True)
label = "J.O.B.S.: an old computer showing J.O.B.S. on its screen"
(out / "monitor.svg").write_text(computer_svg(True, label), encoding="utf-8")
(out / "monitor-still.svg").write_text(computer_svg(False, label), encoding="utf-8")
(out / "icon.svg").write_text(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 30 28" shape-rendering="crispEdges" role="img" '
    f'aria-label="J.O.B.S.">{rects(mini().px)}</svg>', encoding="utf-8")
# PNG icon for the Linux app menu (written by the app into ~/.local/share/icons).
from PIL import Image  # noqa: E402

small = Image.new("RGBA", (30, 28), (0, 0, 0, 0))
for (x, y), colour in mini().px.items():
    if colour:
        small.putpixel((x, y), tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5)) + (255,))
icon = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
big = small.resize((240, 224), Image.NEAREST)  # 8x8 per pixel: stays sharp
icon.paste(big, (8, 16))
icon.save(out / "icon-256.png", optimize=True)
print(f"Written to {out}")
