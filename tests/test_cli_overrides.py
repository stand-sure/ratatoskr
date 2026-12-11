"""CLI flags must reach the settings every module already imported.

Runs in a subprocess: the bug was an import-order one (``settings`` is built when
``api_agent.__main__`` is imported, before argv is parsed), so only a fresh
interpreter reproduces it faithfully. It also keeps the suite's shared
``settings`` singleton untouched.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

PRIVATE_URL = "http://127.0.0.1:8080/graphql"

_SCRIPT = """
import json, sys
import api_agent.__main__ as cli
from api_agent.config import settings
from api_agent.context import MissingHeaderError, validate_target_url

cli.configure_from_cli(sys.argv[1:])
try:
    validate_target_url({url!r}, "graphql")
    private_ok = True
except MissingHeaderError:
    private_ok = False
print(json.dumps({{
    "private_ok": private_ok,
    "transport": settings.TRANSPORT,
    "provider": settings.PROVIDER,
    "log_format": settings.LOG_FORMAT,
    "schema_reduction": settings.SCHEMA_REDUCTION_ENABLED,
}}))
"""


def _run(tmp_path: Path, *argv: str) -> dict:
    # Clean env + empty cwd so neither API_AGENT_* vars nor a .env file leak in.
    env = {k: v for k, v in os.environ.items() if not k.startswith("API_AGENT_")}
    proc = subprocess.run(
        [sys.executable, "-c", _SCRIPT.format(url=PRIVATE_URL), *argv],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_without_profile_private_ips_stay_blocked(tmp_path: Path) -> None:
    out = _run(tmp_path)
    assert out["private_ok"] is False
    assert out["transport"] == "streamable-http"


def test_profile_local_reaches_runtime_ssrf_check(tmp_path: Path) -> None:
    out = _run(tmp_path, "--profile", "local")
    assert out["private_ok"] is True
    assert out["log_format"] == "console"
    assert out["schema_reduction"] is False


def test_cli_flags_reach_imported_settings(tmp_path: Path) -> None:
    out = _run(tmp_path, "--transport", "sse", "--provider", "anthropic")
    assert out["transport"] == "sse"
    assert out["provider"] == "anthropic"
