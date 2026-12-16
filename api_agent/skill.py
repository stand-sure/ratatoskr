"""The ratatoskr usage skill bundled in this package, and a safe way to install it.

The skill lives at ``api_agent/.agents/skills/ratatoskr`` (the layout that
library-skills and other bundling packages use). ``install`` copies it into an
agent's skills directory and records what it wrote, so a later install updates an
untouched copy but never overwrites a directory it did not create, or one the user
has edited (unless ``force``).
"""

from __future__ import annotations

import hashlib
import json
import shutil
from importlib import metadata, resources
from pathlib import Path

NAME = "ratatoskr"
RECORD = ".ratatoskr-skill.json"
DEFAULT_DEST = "~/.agents/skills"


class SkillInstallError(Exception):
    """An install that would overwrite something it should not."""


def skill_dir() -> Path:
    """The bundled skill directory inside the installed package."""
    return Path(str(resources.files("api_agent").joinpath(".agents", "skills", NAME)))


def package_version() -> str:
    try:
        return metadata.version("api-agent-ratatoskr")
    except metadata.PackageNotFoundError:
        return "unknown"


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _files(root: Path) -> dict[str, str]:
    """Relative path -> sha256 for every file under root, except the record."""
    return {
        p.relative_to(root).as_posix(): _digest(p)
        for p in sorted(root.rglob("*"))
        if p.is_file() and p.name != RECORD
    }


def _check_existing(target: Path, force: bool) -> None:
    record_path = target / RECORD
    if target.is_symlink() or not record_path.is_file():
        raise SkillInstallError(
            f"{target} exists and was not installed by ratatoskr; move or delete it first"
        )
    try:
        recorded = json.loads(record_path.read_text())["files"]
    except (ValueError, KeyError, TypeError):
        recorded = None
    if recorded != _files(target) and not force:
        raise SkillInstallError(
            f"{target} has been edited since it was installed; "
            "re-run with --force to replace it (your edits will be lost)"
        )


def install(dest: Path | str, force: bool = False) -> Path:
    """Copy the skill to ``dest/ratatoskr`` and return that path."""
    target = Path(dest).expanduser() / NAME
    if target.exists() or target.is_symlink():
        _check_existing(target, force)
        shutil.rmtree(target)
    shutil.copytree(skill_dir(), target, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
    record = {"name": NAME, "version": package_version(), "files": _files(target)}
    (target / RECORD).write_text(json.dumps(record, indent=2) + "\n")
    return target
