"""The bundled usage skill: its content stays true to the code, and it installs safely."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from api_agent import multi, skill
from api_agent.config import Settings

SKILL = skill.skill_dir()


def _text() -> str:
    return "\n".join(p.read_text() for p in sorted(Path(SKILL).rglob("*.md")))


def _frontmatter() -> dict[str, str]:
    head = (Path(SKILL) / "SKILL.md").read_text().split("---")[1]
    return dict(line.split(": ", 1) for line in head.strip().splitlines())


# --- content -------------------------------------------------------------------


def test_skill_ships_inside_the_package():
    assert Path(SKILL).parts[-4:] == ("api_agent", ".agents", "skills", "ratatoskr")
    assert (Path(SKILL) / "SKILL.md").is_file()


def test_frontmatter_follows_the_agent_skills_format():
    meta = _frontmatter()
    assert meta["name"] == Path(SKILL).name == "ratatoskr"
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", meta["name"])
    assert 0 < len(meta["description"]) <= 1024


def test_skill_md_links_every_reference_and_only_real_ones():
    body = (Path(SKILL) / "SKILL.md").read_text()
    linked = set(re.findall(r"\]\((references/[^)]+)\)", body))
    present = {f"references/{p.name}" for p in (Path(SKILL) / "references").glob("*.md")}
    assert linked == present


def test_every_api_agent_setting_named_exists():
    fields = set(Settings.model_fields)
    named = set(re.findall(r"\bAPI_AGENT_([A-Z][A-Z0-9_]*[A-Z0-9])\b", _text()))
    assert named, "expected the skill to name some settings"
    assert sorted(named - fields) == []


def test_every_ratatoskr_multi_subcommand_named_exists(capsys):
    named = set(re.findall(r"ratatoskr-multi ([a-z][a-z-]+)", _text()))
    with pytest.raises(SystemExit):
        multi.main(["--help"])
    help_text = capsys.readouterr().out
    assert named and all(re.search(rf"\b{re.escape(cmd)}\b", help_text) for cmd in named)


def test_instances_file_example_validates(tmp_path):
    text = (Path(SKILL) / "references" / "setup.md").read_text()
    blocks = re.findall(r"```toml\n(.*?)```", text, re.S)
    full = next(b for b in blocks if b.startswith("version = 1"))
    path = tmp_path / "instances.toml"
    path.write_text(full)
    cfg = multi.load_config(str(path))
    assert [i.name for i in cfg.instances] == ["billing"]


# --- install -------------------------------------------------------------------


def test_install_copies_the_skill_with_a_record(tmp_path):
    target = skill.install(tmp_path)
    assert target == tmp_path / "ratatoskr"
    assert (target / "SKILL.md").read_text() == (Path(SKILL) / "SKILL.md").read_text()
    assert (target / "references" / "setup.md").is_file()
    record = json.loads((target / skill.RECORD).read_text())
    assert record["version"] == skill.package_version()


def test_install_again_replaces_an_untouched_copy(tmp_path):
    target = skill.install(tmp_path)
    record = json.loads((target / skill.RECORD).read_text())
    (target / skill.RECORD).write_text(json.dumps({**record, "version": "0.0.1"}))
    skill.install(tmp_path)
    assert json.loads((target / skill.RECORD).read_text())["version"] == skill.package_version()


def test_install_refuses_a_directory_it_did_not_create(tmp_path):
    (tmp_path / "ratatoskr").mkdir()
    (tmp_path / "ratatoskr" / "SKILL.md").write_text("mine")
    with pytest.raises(skill.SkillInstallError, match="not installed by ratatoskr"):
        skill.install(tmp_path, force=True)
    assert (tmp_path / "ratatoskr" / "SKILL.md").read_text() == "mine"


def test_install_refuses_a_symlink(tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "ratatoskr").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(skill.SkillInstallError, match="not installed by ratatoskr"):
        skill.install(tmp_path, force=True)


def test_install_keeps_local_edits_unless_forced(tmp_path):
    target = skill.install(tmp_path)
    (target / "SKILL.md").write_text("edited")
    with pytest.raises(skill.SkillInstallError, match="edited"):
        skill.install(tmp_path)
    assert (target / "SKILL.md").read_text() == "edited"
    skill.install(tmp_path, force=True)
    assert (target / "SKILL.md").read_text() != "edited"


def test_install_creates_the_destination(tmp_path):
    assert skill.install(tmp_path / "a" / "b").is_dir()


# --- CLI -------------------------------------------------------------------------


def test_cli_path_prints_the_bundled_directory(capsys):
    assert multi.main(["skill", "path"]) == 0
    assert capsys.readouterr().out.strip() == str(SKILL)


def test_cli_install_to_dest(tmp_path, capsys):
    assert multi.main(["skill", "install", "--dest", str(tmp_path)]) == 0
    assert (tmp_path / "ratatoskr" / "SKILL.md").is_file()
    assert str(tmp_path / "ratatoskr") in capsys.readouterr().out


def test_cli_install_defaults_to_user_agents_skills(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert multi.main(["skill", "install"]) == 0
    assert (tmp_path / ".agents" / "skills" / "ratatoskr" / "SKILL.md").is_file()


def test_cli_install_refusal_exits_nonzero(tmp_path, capsys):
    (tmp_path / "ratatoskr").mkdir()
    assert multi.main(["skill", "install", "--dest", str(tmp_path)]) == 2
    assert "not installed by ratatoskr" in capsys.readouterr().err
