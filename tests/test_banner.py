"""The squirrel header: drawn only where a terminal can show it."""

from io import StringIO
from typing import Literal

import pytest
from rich.console import Console
from rich.text import Text

from api_agent import banner, terminal_icon


def _console(
    force_terminal: bool = True,
    color_system: Literal["standard", "256", "truecolor"] = "truecolor",
    width: int = 100,
    no_color: bool | None = None,  # None: Rich reads NO_COLOR from the environment
) -> tuple[Console, StringIO]:
    out = StringIO()
    console = Console(
        file=out,
        highlight=False,
        force_terminal=force_terminal,
        color_system=color_system,
        width=width,
        no_color=no_color,
    )
    return console, out


LINES = [Text("ratatoskr doctor", style="bold"), Text("3.5.0")]
PLAIN = Text("ratatoskr doctor  3.5.0")


def test_icon_data_is_square_and_uses_its_palette():
    rows = terminal_icon.PIXELS
    assert len(rows) == len(rows[0])
    assert {len(row) for row in rows} == {len(rows)}
    digits = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    used = {c for row in rows for c in row if c != "."}
    assert used <= set(digits[: len(terminal_icon.PALETTE)])
    assert all(c.startswith("#") and len(c) == 7 for c in terminal_icon.PALETTE)


def test_art_is_half_as_tall_as_the_icon():
    art = banner.icon_rows()
    assert len(art) == len(terminal_icon.PIXELS) // 2
    assert {len(row.plain) for row in art} == {len(terminal_icon.PIXELS[0])}


def test_header_shows_the_squirrel_and_the_lines_in_a_truecolor_terminal():
    console, out = _console()
    banner.header(console, LINES, PLAIN)
    text = out.getvalue()
    assert "▀" in text or "▄" in text
    assert "ratatoskr doctor" in text and "3.5.0" in text
    assert "\x1b[38;2;" in text  # truecolor foreground


def test_transparent_pixels_get_no_colour():
    rows = banner.icon_rows()
    blank = [span for row in rows for span in row.spans if not str(span.style).strip()]
    assert blank == []  # spaces are left unstyled, not painted with a background
    assert any(" " in row.plain for row in rows)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"force_terminal": False},
        {"no_color": True},
        {"color_system": "standard"},
        {"width": 40},
    ],
    ids=["not-a-terminal", "no-color", "8-colours", "too-narrow"],
)
def test_header_falls_back_to_the_plain_line(kwargs):
    console, out = _console(**kwargs)
    banner.header(console, LINES, PLAIN)
    text = out.getvalue()
    assert "▀" not in text and "▄" not in text
    assert "ratatoskr doctor  3.5.0" in text


def test_shows_icon_respects_no_color_env(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    console, _ = _console()
    assert not banner.shows_icon(console, LINES)
