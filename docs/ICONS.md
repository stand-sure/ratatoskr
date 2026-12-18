# Icons

| File | Use |
|------|-----|
| `ratatoskr-emblem.png` | README header. Ratatoskr inside a ring of Yggdrasil's roots and branches, for the Norse origin. Shown at full size only: the ring blurs below about 64 px. |
| `ratatoskr-icon.png` | Small uses: favicon, avatar, terminal header. The leaping squirrel stays readable at 32×32. |
| `ratatoskr-logo.png` | The earlier neon logo. Kept as a project asset; the PyPI pages for 3.5.0 and older still show it. |

Both new images are 512×512 PNGs: cyan, teal and green on `#0d1117`, with no text. They were generated on 2026-12-18 with the Nano Banana image generator in the Antigravity CLI.

The squirrel beside the `ratatoskr-multi doctor` and `up` headers is `ratatoskr-icon.png` as 24×24 pixel art in `api_agent/terminal_icon.py`, shown only in 256-colour or truecolor terminals. After changing the icon, regenerate it with `uv run --with pillow python scripts/make_terminal_icon.py` (add `--preview out.png` to see the result).

The icons are trademarks of the project and are not covered by the MIT License. See [TRADEMARK.md](../TRADEMARK.md).
