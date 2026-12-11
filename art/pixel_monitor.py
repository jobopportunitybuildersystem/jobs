# SPDX-License-Identifier: AGPL-3.0-or-later
"""The J.O.B.S. pixel-art computer, drawn from code (one grid cell = one pixel).

Used by art/make_art.py (the SVGs the app shows) and desktop/make_icon.py (the app
icon). Changing the art means editing this file and running both scripts.
"""

from __future__ import annotations

# 5x7 letters for the big "J.O.B.S." and 3x5 letters for the small screen text.
F5 = {"J": ["..###", "...#.", "...#.", "...#.", "#..#.", "#..#.", ".##.."],
      "O": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
      "B": ["####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."],
      "S": [".####", "#....", "#....", ".###.", "....#", "....#", "####."],
      ".": [".", ".", ".", ".", ".", ".", "#"]}
F3 = {"A": [".#.", "#.#", "###", "#.#", "#.#"], "B": ["##.", "#.#", "##.", "#.#", "##."], "E": ["###", "#..", "##.", "#..", "###"],
      "G": [".##", "#..", "#.#", "#.#", ".##"], "J": ["..#", "..#", "..#", "#.#", ".#."], "K": ["#.#", "#.#", "##.", "#.#", "#.#"],
      "N": ["##.", "#.#", "#.#", "#.#", "#.#"], "O": ["###", "#.#", "#.#", "#.#", "###"], "P": ["##.", "#.#", "##.", "#..", "#.."],
      "R": ["##.", "#.#", "##.", "#.#", "#.#"], "S": [".##", "#..", ".#.", "..#", "##."], "T": ["###", ".#.", ".#.", ".#.", ".#."],
      "U": ["#.#", "#.#", "#.#", "#.#", "###"], ":": [".", "#", ".", "#", "."], ">": ["#..", ".#.", "..#", ".#.", "#.."],
      " ": ["..", "..", "..", "..", ".."]}

K = "#0B1B4D"          # outline
CASE, HI, LO, BEZEL = "#8ED3F0", "#D2F1FF", "#5AA9D6", "#5FA8D8"
SCREEN, SCAN, CYAN = "#0E1F4F", "#11255C", "#7FE3FF"
WHITE, SHADOW = "#F2FBFF", "#2C6FE0"


class Grid:
    def __init__(self):
        self.px: dict[tuple[int, int], str | None] = {}

    def rect(self, x0, y0, x1, y1, c):
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                self.px[(x, y)] = c

    def box(self, x0, y0, x1, y1, fill, line, cut=1):
        """Filled rectangle with a 1-px outline and diagonal (cut) corners."""
        self.rect(x0, y0, x1, y1, line)
        self.rect(x0 + 1, y0 + 1, x1 - 1, y1 - 1, fill)
        for i in range(cut + 1):
            for j in range(cut + 1 - i):
                for p in [(x0 + i, y0 + j), (x1 - i, y0 + j), (x0 + i, y1 - j), (x1 - i, y1 - j)]:
                    if i + j < cut:
                        self.px.pop(p, None)
                    else:
                        self.px[p] = line

    def scan(self, x0, y0, x1, y1, a, b):
        for y in range(y0, y1 + 1):
            self.rect(x0, y, x1, y, a if y % 2 else b)


def glyph(ch, x, y, font, col, shadow=None) -> dict:
    px = {}
    rows = font[ch]
    if shadow:
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                if v == "#":
                    px[(x + c + 1, y + r + 1)] = shadow
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            if v == "#":
                px[(x + c, y + r)] = col
    return px


def bold_glyph(ch, x, y, col, shadow) -> dict:
    """5x7 letter made bold (each pixel doubled to the right) with a 1-px shadow."""
    pts = {(x + c + dx, y + r) for r, row in enumerate(F5[ch]) for c, v in enumerate(row) if v == "#" for dx in (0, 1)}
    px = {(a + 1, b + 1): shadow for a, b in pts if (a + 1, b + 1) not in pts}
    px.update({p: col for p in pts})
    return px


def text_px(text, x, y, font, col) -> tuple[dict, int]:
    px = {}
    for ch in text:
        px.update(glyph(ch, x, y, font, col))
        x += len(font[ch][0]) + 1
    return px, x


def rects(px: dict) -> str:
    out = []
    for y in sorted({y for _, y in px}):
        xs = sorted(x for x, yy in px if yy == y and px[(x, yy)])
        i = 0
        while i < len(xs):
            x0, col = xs[i], px[(xs[i], y)]
            j = i
            while j + 1 < len(xs) and xs[j + 1] == xs[j] + 1 and px[(xs[j + 1], y)] == col:
                j += 1
            out.append(f'<rect x="{x0}" y="{y}" width="{xs[j] - x0 + 1}" height="1" fill="{col}"/>')
            i = j + 1
    return "".join(out)


def computer() -> tuple[Grid, list[tuple[dict, float]], tuple[int, int]]:
    """The all-in-one computer (70x68). Returns the still parts, the screen text as
    (pixels, seconds after start) layers, and where the blinking cursor sits."""
    g = Grid()
    g.box(1, 1, 68, 67, CASE, K, 2)
    g.rect(3, 2, 66, 2, HI); g.rect(2, 3, 2, 64, HI); g.rect(3, 65, 66, 66, LO); g.rect(67, 3, 67, 64, LO)
    g.box(5, 4, 64, 47, BEZEL, K, 3)
    g.rect(8, 5, 61, 5, "#3F86B8"); g.rect(6, 8, 6, 43, "#3F86B8"); g.rect(8, 46, 61, 46, "#BDE8FA"); g.rect(63, 8, 63, 43, "#BDE8FA")
    g.box(8, 7, 61, 44, SCREEN, "#081536", 2)
    g.scan(9, 8, 60, 43, SCREEN, SCAN)
    g.rect(55, 8, 58, 8, "#2A4C99"); g.rect(59, 9, 59, 11, "#2A4C99")          # glare
    g.rect(10, 15, 59, 15, "#1F3F8A")                                          # line under the status
    g.box(10, 24, 59, 34, None, CYAN, 0); g.scan(11, 25, 58, 33, SCREEN, SCAN)  # box around the name
    g.px.update(text_px("PROGRESS", 11, 37, F3, CYAN)[0])
    g.box(43, 37, 59, 41, SCREEN, CYAN, 0)
    for i in range(5):
        g.rect(45 + i * 3, 39, 46 + i * 3, 39, "#1F3F8A")
    g.box(10, 52, 14, 56, "#3FA9F5", K, 1); g.rect(11, 53, 11, 53, "#BDE8FA")  # power button
    for i in range(3):
        g.box(18 + i * 5, 53, 20 + i * 5, 55, "#4CFF7A", K, 0)                # lights
    g.box(36, 52, 61, 58, LO, K, 1); g.rect(39, 54, 58, 55, K); g.rect(55, 57, 58, 57, "#3F86B8")  # floppy slot

    layers = [(text_px("STATUS: OK", 11, 9, F3, CYAN)[0], 0.2)]
    t, x = 0.7, 11
    for ch in ">RUN JOBS":
        if ch != " ":
            layers.append((glyph(ch, x, 17, F3, CYAN), t))
            t += 0.12
        x += len(F3[ch][0]) + 1
    cursor = (x + 1, 21)
    t, x = t + 0.3, 15
    for ch in "J.O.B.S.":
        layers.append((bold_glyph(ch, x, 26, WHITE, SHADOW), t))
        t += 0.15
        x += len(F5[ch][0]) + 2
    for i in range(3):
        t += 0.35
        layers.append(({(45 + i * 3, 39): CYAN, (46 + i * 3, 39): CYAN}, t))
    return g, layers, cursor


def computer_svg(animated: bool, label: str) -> str:
    g, layers, (cx, cy) = computer()
    body = rects(g.px)
    if animated:
        # SMIL animation (not CSS), so it works under the app's strict style policy.
        for px, t in layers:
            body += (f'<g opacity="0"><set attributeName="opacity" to="1" begin="{t:.2f}s" fill="freeze"/>'
                     f'{rects(px)}</g>')
        body += (f'<rect x="{cx}" y="{cy}" width="3" height="1" fill="{WHITE}">'
                 '<animate attributeName="opacity" values="1;0" dur="1.1s" calcMode="discrete" repeatCount="indefinite"/></rect>')
    else:
        all_px = {}
        for px, _ in layers:
            all_px.update(px)
        body += rects(all_px) + f'<rect x="{cx}" y="{cy}" width="3" height="1" fill="{WHITE}"/>'
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 70 68" shape-rendering="crispEdges" role="img" '
            f'aria-label="{label}">{body}</svg>')


def icon_big() -> dict:
    """App icon for 128 px and up: the dashboard computer as its start-up animation ends."""
    g, layers, _ = computer()
    px = dict(g.px)
    for layer, _t in layers:
        px.update(layer)
    return px


def icon_small() -> dict:
    """App icon for 16-64 px: the same computer, its screen showing only "JOBS" in double-size
    letters (10x14) that fill it, so the name stays readable. ("J.O.B.S." with its dots is too
    wide at double size: 62 px for a 52-px screen.)"""
    g, _, _ = computer()
    g.scan(9, 8, 60, 43, SCREEN, SCAN)                                      # clear the screen
    g.rect(55, 8, 58, 8, "#2A4C99"); g.rect(59, 9, 59, 11, "#2A4C99")      # glare back on
    pts, x = set(), 12  # 4 letters x 10 + 3 gaps x 2 = 46 px, centred; 14 rows + shadow, centred
    for ch in "JOBS":
        for r, row in enumerate(F5[ch]):
            for c, v in enumerate(row):
                if v == "#":
                    pts |= {(x + 2 * c + dx, 18 + 2 * r + dy) for dx in (0, 1) for dy in (0, 1)}
        x += 12
    for a, b in pts:
        if (a + 1, b + 1) not in pts:
            g.px[(a + 1, b + 1)] = SHADOW
    for p in pts:
        g.px[p] = WHITE
    return g.px


def mini() -> Grid:
    """Small computer with just "J" on the screen (30x28): app icon and header logo."""
    g = Grid()
    g.box(1, 1, 28, 23, CASE, K, 2)
    g.rect(3, 2, 26, 2, HI); g.rect(2, 3, 2, 21, HI); g.rect(3, 22, 26, 22, LO)
    g.box(3, 3, 26, 20, SCREEN, "#081536", 1)
    g.scan(4, 4, 25, 19, SCREEN, SCAN)
    for (x, y), c in bold_glyph("J", 9, 8, WHITE, SHADOW).items():
        g.px[(x, y)] = c
    g.rect(23, 21, 24, 21, "#4CFF7A")
    g.box(11, 23, 18, 25, CASE, K, 0)
    g.box(7, 25, 22, 27, CASE, K, 0)
    return g
