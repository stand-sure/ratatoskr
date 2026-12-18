"""A header with the leaping squirrel beside it, for terminals that can show it.

Two ways to draw it, both 24 columns by 12 rows:

- **A real image** (assets/terminal-icon.png) in terminals with an image protocol: kitty
  graphics (kitty, Ghostty) or iTerm2 inline images (iTerm2, WezTerm). These are found
  from the environment variables the terminals set. Inside tmux or screen, which hide
  or block the protocols, the block version is used instead.
- **Quadrant blocks** everywhere else that has 256 colours or truecolor: each cell is a
  2x2 glyph with one foreground and one background colour. Transparent parts stay
  unstyled, so the squirrel sits on the terminal's own background, dark or light.

Piped output, NO_COLOR, 8-colour terminals and narrow windows get the caller's plain
line instead, so logs and tests see plain text.
"""

from __future__ import annotations

import base64
import functools
import os
from collections.abc import Mapping
from importlib import resources
from typing import Any

from rich.text import Text

from . import terminal_icon

_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
_GAP = 2
COLS = len(terminal_icon.CELLS[0]) // 3
ROWS = len(terminal_icon.CELLS)
_KITTY_CHUNK = 4096


def _colour(code: str) -> str | None:
    return None if code == "." else terminal_icon.PALETTE[_DIGITS.index(code)]


def icon_rows() -> list[Text]:
    """The squirrel as quadrant-block text rows."""
    rows: list[Text] = []
    for line in terminal_icon.CELLS:
        row = Text()
        for i in range(0, len(line), 3):
            glyph, fg, bg = line[i], _colour(line[i + 1]), _colour(line[i + 2])
            if fg and bg:
                row.append(glyph, style=f"{fg} on {bg}")
            elif fg:
                row.append(glyph, style=fg)
            else:
                row.append(glyph)
        rows.append(row)
    return rows


def image_protocol(environ: Mapping[str, str]) -> str | None:
    """ "kitty" or "iterm" when the terminal can show images that way, else None."""
    if environ.get("TMUX") or environ.get("STY"):
        return None
    term = environ.get("TERM", "")
    program = environ.get("TERM_PROGRAM", "")
    if environ.get("KITTY_WINDOW_ID") or "kitty" in term or program == "ghostty":
        return "kitty"
    if "ghostty" in term:
        return "kitty"
    if program in ("iTerm.app", "WezTerm") or environ.get("LC_TERMINAL") == "iTerm2":
        return "iterm"
    return None


@functools.lru_cache(maxsize=1)
def _png_base64() -> str:
    data = resources.files("api_agent").joinpath("assets/terminal-icon.png").read_bytes()
    return base64.standard_b64encode(data).decode("ascii")


def image_sequence(protocol: str) -> str:
    """The escape sequence that draws the PNG over COLS x ROWS cells at the cursor."""
    payload = _png_base64()
    if protocol == "iterm":
        return (
            f"\x1b]1337;File=inline=1;width={COLS};height={ROWS};"
            f"preserveAspectRatio=1:{payload}\x07"
        )
    chunks = [payload[i : i + _KITTY_CHUNK] for i in range(0, len(payload), _KITTY_CHUNK)]
    parts = []
    for n, chunk in enumerate(chunks):
        more = 1 if n < len(chunks) - 1 else 0
        # First chunk: transmit and show a PNG over COLS x ROWS cells, cursor left in
        # place (C=1), no replies (q=2). Later chunks carry only the continuation flag.
        keys = f"a=T,f=100,c={COLS},r={ROWS},C=1,q=2,m={more}" if n == 0 else f"m={more}"
        parts.append(f"\x1b_G{keys};{chunk}\x1b\\")
    return "".join(parts)


def shows_icon(console: Any, lines: list[Text]) -> bool:
    """True when *console* is a colour terminal wide enough for the icon and *lines*."""
    if not console.is_terminal or console.no_color:
        return False
    if console.color_system not in ("256", "truecolor"):
        return False
    widest = max((line.cell_len for line in lines), default=0)
    return console.width >= COLS + _GAP + widest


def header(
    console: Any, lines: list[Text], plain: Text, environ: Mapping[str, str] | None = None
) -> None:
    """Print *lines* beside the squirrel, or just *plain* where the icon can't show."""
    if not shows_icon(console, lines):
        console.print(plain, soft_wrap=True)
        return
    from rich.table import Table

    protocol = image_protocol(os.environ if environ is None else environ)
    if protocol:
        # Make room first (the screen may scroll), go back up, draw the image there and
        # return the cursor, then print the text beside a blank column the image covers.
        out = console.file
        out.write("\n" * ROWS + f"\x1b[{ROWS}A\x1b7" + image_sequence(protocol) + "\x1b8")
        out.flush()
        art = Text("\n".join(" " * COLS for _ in range(ROWS)))
    else:
        art = Text("\n").join(icon_rows())
    grid = Table.grid(padding=(0, _GAP))
    grid.add_column(no_wrap=True)
    grid.add_column(vertical="middle", no_wrap=True)
    grid.add_row(art, Text("\n").join(lines))
    console.print(grid)
