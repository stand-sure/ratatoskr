"""--version on both console scripts."""

from __future__ import annotations

import pytest

from api_agent import __main__ as server_cli
from api_agent import multi, skill


def test_multi_version_prints_package_version(capsys) -> None:
    with pytest.raises(SystemExit) as exc:
        multi.main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"ratatoskr-multi {skill.package_version()}"


def test_multi_version_needs_no_subcommand(capsys) -> None:
    """The subcommand is required, but --version must still work alone."""
    with pytest.raises(SystemExit) as exc:
        multi.main(["--version"])
    assert exc.value.code == 0
    assert "required" not in capsys.readouterr().err


def test_api_agent_version_prints_package_version(capsys) -> None:
    with pytest.raises(SystemExit) as exc:
        server_cli.parse_args(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"api-agent {skill.package_version()}"
