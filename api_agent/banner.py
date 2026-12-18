"""A header with the leaping squirrel beside it, for terminals that can show it.

The art is half-block characters: each cell is two pixels, the top one as the
foreground of "▀" and the bottom one as its background. Transparent pixels stay
unstyled, so the squirrel sits on the terminal's own background, dark or light.
Anywhere else (piped output, NO_COLOR, 8-colour terminals, narrow windows) the
caller's plain line is printed instead, so logs and tests see plain text.
"""

from __future__ import annotations

from typing import Any

from rich.text import Text

from . import terminal_icon

_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
_GAP = 2


def _colour(ch: str) -> str | None:
    return None if ch == "." else terminal_icon.PALETTE[_DIGITS.index(ch)]


def icon_rows() -> list[Text]:
    """The squirrel as terminal rows, two pixel rows per text row."""
    pixels = terminal_icon.PIXELS
    rows: list[Text] = []
    for y in range(0, len(pixels) - 1, 2):
        row = Text()
        for top_ch, bottom_ch in zip(pixels[y], pixels[y + 1], strict=True):
            top, bottom = _colour(top_ch), _colour(bottom_ch)
            if top and bottom:
                row.append("▀", style=f"{top} on {bottom}")
            elif top:
                row.append("▀", style=top)
            elif bottom:
                row.append("▄", style=bottom)
            else:
                row.append(" ")
        rows.append(row)
    return rows


def _icon_width() -> int:
    return len(terminal_icon.PIXELS[0])


def shows_icon(console: Any, lines: list[Text]) -> bool:
    """True when *console* is a colour terminal wide enough for the icon and *lines*."""
    if not console.is_terminal or console.no_color:
        return False
    if console.color_system not in ("256", "truecolor"):
        return False
    widest = max((line.cell_len for line in lines), default=0)
    return console.width >= _icon_width() + _GAP + widest


def header(console: Any, lines: list[Text], plain: Text) -> None:
    """Print *lines* beside the squirrel, or just *plain* where the icon can't show."""
    if not shows_icon(console, lines):
        console.print(plain, soft_wrap=True)
        return
    from rich.table import Table

    grid = Table.grid(padding=(0, _GAP))
    grid.add_column(no_wrap=True)
    grid.add_column(vertical="middle", no_wrap=True)
    grid.add_row(Text("\n").join(icon_rows()), Text("\n").join(lines))
    console.print(grid)
