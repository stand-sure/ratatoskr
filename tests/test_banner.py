"""The squirrel header: drawn only where a terminal can show it."""

import base64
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
BLOCKS = "▘▝▀▖▌▞▛▗▚▐▜▄▙▟█"
NO_IMAGES: dict[str, str] = {}


def _has_blocks(text: str) -> bool:
    return any(ch in text for ch in BLOCKS)


def test_icon_cells_are_glyph_fg_bg_triples_from_the_palette():
    rows = terminal_icon.CELLS
    assert len({len(row) for row in rows}) == 1 and len(rows[0]) % 3 == 0
    codes = set(
        "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"[
            : len(terminal_icon.PALETTE)
        ]
    )
    for row in rows:
        for i in range(0, len(row), 3):
            assert row[i] in BLOCKS + " "
            assert {row[i + 1], row[i + 2]} <= codes | {"."}
    assert all(c.startswith("#") and len(c) == 7 for c in terminal_icon.PALETTE)


def test_art_is_cols_by_rows():
    art = banner.icon_rows()
    assert len(art) == banner.ROWS == 12
    assert {row.cell_len for row in art} == {banner.COLS} == {24}


def test_header_shows_the_squirrel_and_the_lines_in_a_truecolor_terminal():
    console, out = _console()
    banner.header(console, LINES, PLAIN, NO_IMAGES)
    text = out.getvalue()
    assert _has_blocks(text)
    assert "ratatoskr doctor" in text and "3.5.0" in text
    assert "\x1b[38;2;" in text  # truecolor foreground
    assert "\x1b_G" not in text and "\x1b]1337" not in text


def test_transparent_cells_get_no_colour():
    rows = banner.icon_rows()
    assert all(str(span.style).strip() for row in rows for span in row.spans)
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
    banner.header(console, LINES, PLAIN, {"TERM_PROGRAM": "ghostty"})
    text = out.getvalue()
    assert not _has_blocks(text)
    assert "\x1b_G" not in text and "\x1b]1337" not in text
    assert "ratatoskr doctor  3.5.0" in text


def test_shows_icon_respects_no_color_env(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    console, _ = _console()
    assert not banner.shows_icon(console, LINES)


@pytest.mark.parametrize(
    ("environ", "expected"),
    [
        ({"TERM_PROGRAM": "ghostty", "TERM": "xterm-ghostty"}, "kitty"),
        ({"TERM": "xterm-kitty"}, "kitty"),
        ({"KITTY_WINDOW_ID": "1"}, "kitty"),
        ({"TERM_PROGRAM": "iTerm.app"}, "iterm"),
        ({"LC_TERMINAL": "iTerm2"}, "iterm"),
        ({"TERM_PROGRAM": "WezTerm"}, "iterm"),
        ({"TERM_PROGRAM": "Apple_Terminal"}, None),
        ({"TERM_PROGRAM": "ghostty", "TMUX": "/tmp/tmux-1/default,1,0"}, None),
        ({"TERM": "xterm-kitty", "STY": "1.pts"}, None),
        ({}, None),
    ],
)
def test_image_protocol_from_environment(environ, expected):
    assert banner.image_protocol(environ) == expected


def test_kitty_image_is_sent_in_chunks_over_the_icon_cells():
    seq = banner.image_sequence("kitty")
    chunks = seq.split("\x1b\\")[:-1]
    assert chunks[0].startswith(f"\x1b_Ga=T,f=100,c={banner.COLS},r={banner.ROWS},C=1,q=2,m=1;")
    assert chunks[-1].startswith("\x1b_Gm=0;")
    assert all(len(c.split(";", 1)[1]) <= 4096 for c in chunks)
    payload = "".join(c.split(";", 1)[1] for c in chunks)
    assert base64.b64decode(payload).startswith(b"\x89PNG")


def test_iterm_image_is_one_inline_file():
    seq = banner.image_sequence("iterm")
    assert seq.startswith(f"\x1b]1337;File=inline=1;width={banner.COLS};height={banner.ROWS};")
    assert seq.endswith("\x07")
    assert base64.b64decode(seq.split(":", 1)[1][:-1]).startswith(b"\x89PNG")


@pytest.mark.parametrize("program", ["ghostty", "iTerm.app"])
def test_header_draws_the_image_and_keeps_the_text_beside_it(program):
    console, out = _console()
    banner.header(console, LINES, PLAIN, {"TERM_PROGRAM": program})
    text = out.getvalue()
    assert ("\x1b_G" in text) or ("\x1b]1337" in text)
    assert not _has_blocks(text)  # the image replaces the blocks
    assert "\x1b7" in text and "\x1b8" in text  # cursor saved and restored around it
    assert "ratatoskr doctor" in text and "3.5.0" in text


def test_png_ships_in_the_package():
    from importlib import resources

    data = resources.files("api_agent").joinpath("assets/terminal-icon.png").read_bytes()
    assert data.startswith(b"\x89PNG")
