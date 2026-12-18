"""Regenerate the terminal squirrel from docs/ratatoskr-icon.png.

    uv run --with pillow python scripts/make_terminal_icon.py [--preview out.png]

Writes two files, both shipped in the package:

- api_agent/terminal_icon.py: the icon as quadrant-block cells, for any colour terminal.
- api_agent/assets/terminal-icon.png: a small transparent PNG, shown as a real image in
  terminals with an image protocol (kitty graphics or iTerm2 inline images).

Pillow is needed only here, never at run time. The icon's background colour becomes
transparent, so the squirrel sits on whatever background the terminal has.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image  # ty: ignore[import-not-found]  (dev-only: uv run --with pillow)

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "docs" / "ratatoskr-icon.png"
MODULE = ROOT / "api_agent" / "terminal_icon.py"
PNG = ROOT / "api_agent" / "assets" / "terminal-icon.png"
BACKGROUND = (0x0D, 0x11, 0x17)
COLS, ROWS = 24, 12  # terminal cells; a cell is about twice as tall as it is wide
PNG_SIZE = 256
# A pixel this close to the background (sum of channel differences) counts as background.
THRESHOLD = 170
# Each colour channel is rounded to a multiple of STEP, which keeps the palette short.
STEP = 32
DIGITS = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
# Quadrant glyph by mask: 1 upper-left, 2 upper-right, 4 lower-left, 8 lower-right.
QUADRANTS = " ▘▝▀▖▌▞▛▗▚▐▜▄▙▟█"

RGB = tuple[int, int, int]


def _distance(a: RGB, b: RGB) -> int:
    return sum(abs(x - y) for x, y in zip(a, b, strict=True))


def _round(rgb: RGB) -> RGB:
    r, g, b = (min(255, round(v / STEP) * STEP) for v in rgb)
    return (r, g, b)


def _mean(colours: list[RGB]) -> RGB:
    r, g, b = (round(sum(c[i] for c in colours) / len(colours)) for i in range(3))
    return (r, g, b)


def _square_source() -> Image.Image:
    """The icon cropped to its content and padded back to a square."""
    image = Image.open(SOURCE).convert("RGB")
    mask = Image.eval(image.convert("L"), lambda v: 255 if v > 40 else 0)
    left, top, right, bottom = mask.getbbox() or (0, 0, *image.size)
    side = max(right - left, bottom - top)
    square = Image.new("RGB", (side, side), BACKGROUND)
    square.paste(image.crop((left, top, right, bottom)), ((side - (right - left)) // 2, 0))
    return square


def write_png(square: Image.Image) -> None:
    """A transparent PNG: alpha rises smoothly with distance from the background colour."""
    small = square.resize((PNG_SIZE, PNG_SIZE), Image.Resampling.LANCZOS)
    rgba = Image.new("RGBA", small.size)
    lo, hi = 40, THRESHOLD
    rgba.putdata(
        [
            (*rgb, max(0, min(255, round((_distance(rgb, BACKGROUND) - lo) * 255 / (hi - lo)))))
            for rgb in (small.getpixel((x, y)) for y in range(PNG_SIZE) for x in range(PNG_SIZE))
        ]
    )
    PNG.parent.mkdir(parents=True, exist_ok=True)
    rgba.save(PNG, optimize=True)


def cells(square: Image.Image) -> list[list[tuple[str, RGB | None, RGB | None]]]:
    """Quadrant cells: (glyph, foreground, background), None meaning transparent."""
    small = square.resize((COLS * 2, ROWS * 2), Image.Resampling.LANCZOS)
    grid = [
        [None if _distance(px, BACKGROUND) < THRESHOLD else px for px in row]
        for row in ([small.getpixel((x, y)) for x in range(COLS * 2)] for y in range(ROWS * 2))
    ]
    out = []
    for cy in range(ROWS):
        row = []
        for cx in range(COLS):
            quad = [
                grid[2 * cy][2 * cx],
                grid[2 * cy][2 * cx + 1],
                grid[2 * cy + 1][2 * cx],
                grid[2 * cy + 1][2 * cx + 1],
            ]
            row.append(_cell(quad))
        out.append(row)
    return out


def _cell(quad: list[RGB | None]) -> tuple[str, RGB | None, RGB | None]:
    opaque = [p for p in quad if p is not None]
    if not opaque:
        return (" ", None, None)
    if len(opaque) < 4:  # some transparent: one colour on the terminal's background
        mask = sum(1 << i for i, p in enumerate(quad) if p is not None)
        return (QUADRANTS[mask], _round(_mean(opaque)), None)
    # All four opaque: split into the two most different colours.
    a, b = max(
        ((p, q) for i, p in enumerate(opaque) for q in opaque[i + 1 :]),
        key=lambda pq: _distance(*pq),
    )
    if _distance(a, b) < STEP:
        return ("█", _round(_mean(opaque)), None)
    mask = sum(1 << i for i, p in enumerate(opaque) if _distance(p, a) <= _distance(p, b))
    fg = _mean([p for i, p in enumerate(opaque) if mask & (1 << i)])
    bg = _mean([p for i, p in enumerate(opaque) if not mask & (1 << i)])
    return (QUADRANTS[mask], _round(fg), _round(bg))


def write_module(rows: list[list[tuple[str, RGB | None, RGB | None]]]) -> None:
    palette = sorted({c for row in rows for _, fg, bg in row for c in (fg, bg) if c})
    if len(palette) > len(DIGITS):
        raise SystemExit(f"{len(palette)} colours; raise STEP")
    index = {c: DIGITS[i] for i, c in enumerate(palette)}

    def code(c: RGB | None) -> str:
        return "." if c is None else index[c]

    lines = ["".join(g + code(fg) + code(bg) for g, fg, bg in row) for row in rows]
    body = "\n".join(f'    "{line}",' for line in lines)
    colours = "\n".join('    "#{:02x}{:02x}{:02x}",'.format(*c) for c in palette)
    MODULE.write_text(f'''"""The leaping squirrel as quadrant-block cells. Generated: do not edit.

Made by scripts/make_terminal_icon.py from docs/ratatoskr-icon.png. Each cell in CELLS is
three characters: a quadrant glyph, its foreground and its background, each colour a digit
into PALETTE (0-9, a-z, A-Z) or "." for none.
"""

PALETTE = (
{colours}
)

CELLS = (
{body}
)
''')


def preview(rows: list[list[tuple[str, RGB | None, RGB | None]]], out: Path) -> None:
    """Draw the cells as a terminal would, 10x20 px per cell, on white."""
    w, h = 10, 20
    image = Image.new("RGB", (COLS * w, ROWS * h), (255, 255, 255))
    for cy, row in enumerate(rows):
        for cx, (glyph, fg, bg) in enumerate(row):
            mask = QUADRANTS.index(glyph)
            for i, (dx, dy) in enumerate(((0, 0), (1, 0), (0, 1), (1, 1))):
                colour = fg if mask & (1 << i) else bg
                if colour:
                    block = Image.new("RGB", (w // 2, h // 2), colour)
                    image.paste(block, (cx * w + dx * w // 2, cy * h + dy * h // 2))
    image.save(out)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--preview", type=Path, help="also draw the block version to this PNG")
    args = parser.parse_args()
    square = _square_source()
    rows = cells(square)
    write_module(rows)
    write_png(square)
    if args.preview:
        preview(rows, args.preview)
    print(f"wrote {MODULE.relative_to(ROOT)} and {PNG.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
