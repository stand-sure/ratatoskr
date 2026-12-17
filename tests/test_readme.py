"""README.md is also the PyPI page, where relative paths don't resolve."""

from __future__ import annotations

import re
from pathlib import Path

from api_agent.multi import parse_config

README = (Path(__file__).resolve().parent.parent / "README.md").read_text()


def test_links_and_images_are_absolute() -> None:
    prose = re.sub(r"```.*?```", "", README, flags=re.S)
    targets = re.findall(r"\]\(([^)\s]+)\)", prose) + re.findall(r'(?:src|href)="([^"]+)"', prose)
    relative = [t for t in targets if not t.startswith(("https://", "http://", "#", "mailto:"))]
    assert targets and relative == []


def test_in_page_links_have_a_heading() -> None:
    prose = re.sub(r"```.*?```", "", README, flags=re.S)
    headings = re.findall(r"^#+ (.+)$", prose, flags=re.M)
    slugs = {re.sub(r"[^\w\- ]", "", h.lower()).strip().replace(" ", "-") for h in headings}
    links = set(re.findall(r"""(?:\]\(|href=")#([^)"]+)""", prose))
    assert links - slugs == set()


def test_toml_examples_validate() -> None:
    import tomllib

    blocks = [
        b for b in re.findall(r"```toml\n(.*?)```", README, flags=re.S) if "[[instance]]" in b
    ]
    assert len(blocks) >= 2
    for block in blocks:
        parse_config(tomllib.loads(block))
