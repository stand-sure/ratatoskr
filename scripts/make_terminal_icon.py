"""Regenerate api_agent/terminal_icon.py from docs/ratatoskr-icon.png.

    uv run --with pillow python scripts/make_terminal_icon.py [--size 24] [--preview out.png]

Pillow is needed only here, never at run time. The icon's background colour becomes
transparent, so the art sits on whatever background the terminal has.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image  # ty: ignore[import-not-found]  (dev-only: uv run --with pillow)

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "docs" / "ratatoskr-icon.png"
TARGET = ROOT / "api_agent" / "terminal_icon.py"
BACKGROUND = (0x0D, 0x11, 0x17)
# A pixel this close to the background (sum of channel differences) counts as background.
THRESHOLD = 170
STEP = 32


def _is_background(rgb: tuple[int, int, int]) -> bool:
    return sum(abs(a - b) for a, b in zip(rgb, BACKGROUND, strict=True)) < THRESHOLD


def pixels(size: int) -> list[list[str | None]]:
    """The icon cropped to its content, made square, shrunk to *size*: rows of '#rrggbb' or None."""
    image = Image.open(SOURCE).convert("RGB")
    mask = Image.eval(image.convert("L"), lambda v: 255 if v > 40 else 0)
    left, top, right, bottom = mask.getbbox() or (0, 0, *image.size)
    side = max(right - left, bottom - top)
    square = Image.new("RGB", (side, side), BACKGROUND)
    square.paste(image.crop((left, top, right, bottom)), ((side - (right - left)) // 2, 0))
    small = square.resize((size, size), Image.Resampling.LANCZOS)
    # Rounding each channel keeps the palette short without merging green into teal,
    # as an adaptive quantizer does here.
    small = Image.eval(small, lambda v: min(255, round(v / STEP) * STEP))
    rows: list[list[str | None]] = []
    for y in range(size):
        row: list[str | None] = []
        for x in range(size):
            rgb = small.getpixel((x, y))
            row.append(None if _is_background(rgb) else "#{:02x}{:02x}{:02x}".format(*rgb))
        rows.append(row)
    return rows


def write_module(rows: list[list[str | None]]) -> str:
    palette = sorted({c for row in rows for c in row if c})
    index = {c: i for i, c in enumerate(palette)}
    # One character per pixel: "." is transparent, then 0-9a-z... into the palette.
    digits = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    if len(palette) > len(digits):
        raise SystemExit(f"{len(palette)} colours; reduce --size or raise THRESHOLD")
    lines = ["".join("." if c is None else digits[index[c]] for c in row) for row in rows]
    body = "\n".join(f'    "{line}",' for line in lines)
    colours = "\n".join(f'    "{c}",' for c in palette)
    return f'''"""The leaping squirrel as terminal pixel art. Generated: do not edit.

Made by scripts/make_terminal_icon.py from docs/ratatoskr-icon.png. Each character in
PIXELS is one pixel: "." is transparent, any other is an index into PALETTE (0-9, a-z, A-Z).
"""

PALETTE = (
{colours}
)

PIXELS = (
{body}
)
'''


def preview(rows: list[list[str | None]], out: Path, scale: int = 12) -> None:
    size = len(rows)
    image = Image.new("RGB", (size * scale, size * scale), (255, 255, 255))
    for y, row in enumerate(rows):
        for x, c in enumerate(row):
            if c:
                block = Image.new("RGB", (scale, scale), c)
                image.paste(block, (x * scale, y * scale))
    image.save(out)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--size", type=int, default=24)
    parser.add_argument("--preview", type=Path, help="also write a crisp PNG preview here")
    parser.add_argument("--dry-run", action="store_true", help="don't rewrite the module")
    args = parser.parse_args()
    rows = pixels(args.size)
    if args.preview:
        preview(rows, args.preview)
    if not args.dry_run:
        TARGET.write_text(write_module(rows))
        print(f"wrote {TARGET.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
