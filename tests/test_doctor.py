"""ratatoskr-multi doctor: each check, the exit code, and that no secret is printed."""

from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest

from api_agent import doctor, multi, skill
from api_agent.doctor import Check

SECRET = "sk-sentinel-do-not-print-7f3a"
PASSWORD = "hunter2-sentinel"


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch) -> None:
    """Empty cwd (no ./.env), no network, no real skills directories."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(doctor, "SKILL_DIRS", (tmp_path / "no-agents", tmp_path / "no-claude"))
    monkeypatch.setattr(doctor, "_pypi_latest", lambda: skill.package_version())
    monkeypatch.setattr(doctor, "_load_schema", lambda env: "ok")


def _statuses(checks: list[Check]) -> list[str]:
    return [c.status for c in checks]


def _text(checks: list[Check]) -> str:
    return "\n".join(f"{c.title} {c.detail} {c.fix}" for c in checks)


# --- LLM -----------------------------------------------------------------------


def test_llm_names_the_variable_that_supplies_the_key_not_its_value() -> None:
    checks = doctor.check_llm({"API_AGENT_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": SECRET})
    assert checks[0].status == "ok"
    assert "ANTHROPIC_API_KEY" in _text(checks)
    assert SECRET not in _text(checks)


def test_llm_fails_when_the_only_key_belongs_to_another_provider() -> None:
    checks = doctor.check_llm({"API_AGENT_PROVIDER": "anthropic", "OPENAI_API_KEY": SECRET})
    assert checks[0].status == "fail"
    assert "ANTHROPIC_API_KEY" in checks[0].fix


def test_llm_suggests_the_provider_whose_key_is_set() -> None:
    checks = doctor.check_llm({"ANTHROPIC_API_KEY": SECRET})  # provider defaults to openai
    assert checks[0].status == "fail"
    assert "API_AGENT_PROVIDER=anthropic" in checks[0].fix


def test_llm_openai_compat_needs_a_base_url() -> None:
    checks = doctor.check_llm({"API_AGENT_PROVIDER": "openai-compat"})
    assert checks[0].status == "fail"
    assert "API_AGENT_BASE_URL" in checks[0].fix


def test_llm_rejects_an_unknown_provider() -> None:
    checks = doctor.check_llm({"API_AGENT_PROVIDER": "gemini", "OPENAI_API_KEY": SECRET})
    assert checks[0].status == "fail"


def test_llm_endpoint_is_shown_without_credentials() -> None:
    env = {
        "API_AGENT_PROVIDER": "openai-compat",
        "API_AGENT_BASE_URL": f"http://user:{PASSWORD}@llm.example:8080/v1?key={SECRET}",
    }
    checks = doctor.check_llm(env)
    assert checks[0].status == "ok"
    assert "llm.example:8080" in checks[0].detail
    assert PASSWORD not in _text(checks) and SECRET not in _text(checks)


def test_schema_reduction_warns_when_its_key_has_no_known_endpoint() -> None:
    env = {
        "API_AGENT_PROVIDER": "openai-compat",
        "API_AGENT_BASE_URL": "http://gateway.example/v1",
        "API_AGENT_SCHEMA_REDUCTION_PROVIDER": "anthropic",
        "API_AGENT_SCHEMA_REDUCTION_API_KEY": SECRET,
    }
    reduction = doctor.check_llm(env)[1]
    assert reduction.status == "warn"
    assert "API_AGENT_SCHEMA_REDUCTION_BASE_URL" in reduction.fix


def test_schema_reduction_warns_without_a_key() -> None:
    env = {
        "API_AGENT_PROVIDER": "openai-compat",
        "API_AGENT_BASE_URL": "http://localhost:11434/v1",
        "API_AGENT_SCHEMA_REDUCTION_PROVIDER": "anthropic",
    }
    assert doctor.check_llm(env)[1].status == "warn"


def test_schema_reduction_off_is_skipped() -> None:
    env = {"OPENAI_API_KEY": SECRET, "API_AGENT_SCHEMA_REDUCTION_ENABLED": "false"}
    assert doctor.check_llm(env)[1].status == "skip"


def test_check_llm_leaves_the_process_environment_alone(monkeypatch) -> None:
    monkeypatch.setenv("SOME_UNRELATED_VAR", "kept")
    import os

    before = dict(os.environ)
    doctor.check_llm({"API_AGENT_PROVIDER": "anthropic"})
    assert dict(os.environ) == before


# --- environment ---------------------------------------------------------------


def test_toon_missing_is_a_warning_with_the_install_fix(monkeypatch) -> None:
    def missing(name: str):
        raise ImportError(name)

    monkeypatch.setattr(doctor, "_import", missing)
    check = doctor.check_toon()
    assert check.status == "warn"
    assert "toon_format" in check.fix


def test_newer_release_on_pypi_is_a_warning(monkeypatch) -> None:
    monkeypatch.setattr(doctor, "_pypi_latest", lambda: "999.0.0")
    assert doctor.check_version(offline=False).status == "warn"


def test_pypi_unreachable_is_a_warning_not_a_failure(monkeypatch) -> None:
    def boom() -> str:
        raise OSError("offline")

    monkeypatch.setattr(doctor, "_pypi_latest", boom)
    assert doctor.check_version(offline=False).status == "warn"


def test_offline_skips_the_pypi_check(monkeypatch) -> None:
    def never() -> str:
        raise AssertionError("network used while offline")

    monkeypatch.setattr(doctor, "_pypi_latest", never)
    assert doctor.check_version(offline=True).status == "skip"


# --- skill ---------------------------------------------------------------------


def test_skill_not_installed_is_skipped() -> None:
    assert _statuses(doctor.check_skill()) == ["skip"]


def test_skill_current_copy_is_ok(tmp_path: Path, monkeypatch) -> None:
    dest = tmp_path / "agents"
    skill.install(dest)
    monkeypatch.setattr(doctor, "SKILL_DIRS", (dest,))
    assert _statuses(doctor.check_skill()) == ["ok"]


def test_skill_reached_through_a_symlink_is_checked(tmp_path: Path, monkeypatch) -> None:
    dest = tmp_path / "agents"
    skill.install(dest)
    claude = tmp_path / "claude"
    claude.mkdir()
    (claude / "ratatoskr").symlink_to(dest / "ratatoskr")
    monkeypatch.setattr(doctor, "SKILL_DIRS", (claude,))
    assert _statuses(doctor.check_skill()) == ["ok"]


def test_skill_from_an_older_release_is_a_warning(tmp_path: Path, monkeypatch) -> None:
    dest = tmp_path / "agents"
    target = skill.install(dest)
    (target / "SKILL.md").write_text("old text\n")
    record = json.loads((target / skill.RECORD).read_text())
    record["files"] = skill._files(target)  # untouched since its (older) install
    (target / skill.RECORD).write_text(json.dumps(record))
    monkeypatch.setattr(doctor, "SKILL_DIRS", (dest,))
    check = doctor.check_skill()[0]
    assert check.status == "warn"
    assert "skill install" in check.fix
    assert "--force" not in check.fix


def test_skill_edited_locally_is_a_warning_that_mentions_force(tmp_path: Path, monkeypatch) -> None:
    dest = tmp_path / "agents"
    target = skill.install(dest)
    (target / "SKILL.md").write_text("my edits\n")
    monkeypatch.setattr(doctor, "SKILL_DIRS", (dest,))
    check = doctor.check_skill()[0]
    assert check.status == "warn"
    assert "--force" in check.fix


# --- ports, state, schema ------------------------------------------------------


def test_free_port_is_ok() -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    assert doctor.check_port("127.0.0.1", port).status == "ok"


def test_port_held_by_something_else_fails() -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        check = doctor.check_port("127.0.0.1", port)
    assert check.status == "fail"


def test_port_held_by_a_running_ratatoskr_is_a_warning(monkeypatch) -> None:
    busy = OSError(98, "Address already in use")
    monkeypatch.setattr(doctor, "_bind_error", lambda host, port: busy)
    monkeypatch.setattr(doctor, "_ratatoskr_health", lambda host, port: True)
    check = doctor.check_port("127.0.0.1", 3941)
    assert check.status == "warn"  # doctor is often run while the servers are up
    assert "running" in check.detail


def test_state_dir_that_cannot_be_created_fails(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("")
    assert doctor.check_state_dir(blocker / "sub" / "recipes.db").status == "fail"
    assert doctor.check_state_dir(tmp_path / "new" / "recipes.db").status == "ok"


def test_schema_check_reports_the_servers_own_load_result(monkeypatch) -> None:
    monkeypatch.setattr(doctor, "_load_schema", lambda env: "HTTP 404 from spec.example")
    env = {"API_AGENT_DEFAULT_TARGET_URL": "https://spec.example/openapi.json"}
    check = doctor.check_schema(env, "rest", has_headers=False, offline=False)
    assert check.status == "fail"
    assert "HTTP 404" in check.detail


def test_schema_401_with_configured_headers_is_only_a_warning(monkeypatch) -> None:
    monkeypatch.setattr(doctor, "_load_schema", lambda env: "HTTP 401 from spec.example")
    env = {"API_AGENT_DEFAULT_TARGET_URL": "https://spec.example/openapi.json"}
    check = doctor.check_schema(env, "rest", has_headers=True, offline=False)
    assert check.status == "warn"


@pytest.mark.parametrize("api_type", ["graphql", "grpc", "mcp"])
def test_schema_not_loaded_at_start_up_is_skipped(api_type: str) -> None:
    env = {"API_AGENT_DEFAULT_TARGET_URL": "https://api.example/"}
    assert doctor.check_schema(env, api_type, has_headers=False, offline=False).status == "skip"


def test_schema_check_offline_is_skipped(monkeypatch) -> None:
    monkeypatch.setattr(doctor, "_load_schema", lambda env: pytest.fail("network used"))
    env = {"API_AGENT_DEFAULT_TARGET_URL": "https://spec.example/openapi.json"}
    assert doctor.check_schema(env, "rest", has_headers=False, offline=True).status == "skip"


def test_load_schema_runs_the_server_fetch_and_reports_failure(tmp_path: Path) -> None:
    """The real subprocess path: a missing local spec file is reported, not raised."""
    env = {
        "API_AGENT_DEFAULT_TARGET_URL": str(tmp_path / "missing-openapi.json"),
        "API_AGENT_DEFAULT_API_TYPE": "rest",
    }
    status = doctor._load_schema_subprocess(env)
    assert status and status != "ok"


# --- the command ---------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _write_instances(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "instances.toml"
    path.write_text(body)
    return path


def test_doctor_checks_every_instance_even_after_one_fails(tmp_path: Path, capsys) -> None:
    path = _write_instances(
        tmp_path,
        f"""
version = 1
[defaults]
provider = "anthropic"
[[instance]]
name = "broken"
type = "rest"
url = "https://spec.example/openapi.json?key=${{UNDEFINED_SENTINEL_VAR}}"
port = {_free_port()}
[[instance]]
name = "fine"
type = "graphql"
url = "https://gql.example/graphql"
port = {_free_port()}
""",
    )
    code = multi.main(["doctor", str(path), "--offline"])
    out = capsys.readouterr().out
    assert code == 1
    assert "broken" in out and "UNDEFINED_SENTINEL_VAR" in out
    assert "fine" in out


def test_doctor_without_a_file_checks_this_environment(monkeypatch, capsys) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    monkeypatch.setenv("API_AGENT_PORT", str(_free_port()))
    code = multi.main(["doctor", "--offline"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "OPENAI_API_KEY" in out


def test_doctor_never_prints_secrets(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    monkeypatch.setenv("TARGET_TOKEN", SECRET)
    path = _write_instances(
        tmp_path,
        f"""
version = 1
[defaults]
provider = "openai-compat"
env = {{ API_AGENT_BASE_URL = "http://u:{PASSWORD}@llm.example/v1", API_AGENT_API_KEY = "${{TARGET_TOKEN}}" }}
[[instance]]
name = "api"
type = "rest"
url = "https://u:{PASSWORD}@spec.example/openapi.json?token=${{TARGET_TOKEN}}"
headers = {{ Authorization = "Bearer ${{TARGET_TOKEN}}" }}
port = {_free_port()}
""",
    )
    monkeypatch.setattr(
        doctor, "_load_schema", lambda env: f"HTTP 500 from {env['API_AGENT_DEFAULT_TARGET_URL']}"
    )
    multi.main(["doctor", str(path)])
    captured = capsys.readouterr()
    for stream in (captured.out, captured.err):
        assert SECRET not in stream
        assert PASSWORD not in stream


def test_warnings_alone_exit_zero(monkeypatch, capsys) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    monkeypatch.setenv("API_AGENT_PORT", str(_free_port()))
    monkeypatch.setattr(doctor, "_pypi_latest", lambda: "999.0.0")
    assert multi.main(["doctor"]) == 0
    assert "999.0.0" in capsys.readouterr().out


def test_target_without_an_api_type_warns_instead_of_fetching(monkeypatch) -> None:
    monkeypatch.setattr(doctor, "_load_schema", lambda env: pytest.fail("fetched"))
    env = {
        "OPENAI_API_KEY": SECRET,
        "API_AGENT_PORT": str(_free_port()),
        "API_AGENT_DEFAULT_TARGET_URL": "https://api.example/openapi.json",
    }
    checks = doctor.single_server_sections(env, offline=False)[0].checks
    schema = checks[-1]
    assert schema.status == "warn"
    assert "API_AGENT_DEFAULT_API_TYPE" in schema.fix


def test_rest_target_in_single_server_mode_is_loaded(monkeypatch) -> None:
    seen = []
    monkeypatch.setattr(doctor, "_load_schema", lambda env: seen.append(env) or "ok")
    env = {
        "OPENAI_API_KEY": SECRET,
        "API_AGENT_PORT": str(_free_port()),
        "API_AGENT_DEFAULT_TARGET_URL": "https://api.example/openapi.json",
        "API_AGENT_DEFAULT_API_TYPE": "rest",
    }
    assert doctor.single_server_sections(env, offline=False)[0].checks[-1].status == "ok"
    assert seen


def test_state_dir_check_creates_nothing(tmp_path: Path) -> None:
    target = tmp_path / "new" / "deeper" / "recipes.db"
    assert doctor.check_state_dir(target).status == "ok"
    assert not (tmp_path / "new").exists()


def test_state_dir_skipped_when_recipes_stay_in_memory(tmp_path: Path) -> None:
    settings = doctor._settings_for({"API_AGENT_RECIPE_PERSISTENCE": "memory"})
    blocker = tmp_path / "file"
    blocker.write_text("")
    assert doctor.check_state_dir(blocker / "x" / "recipes.db", settings).status == "skip"


def test_provider_name_case_is_ignored_by_doctor_and_server() -> None:
    from api_agent.config import Settings

    env = {"API_AGENT_PROVIDER": "Anthropic", "ANTHROPIC_API_KEY": SECRET}
    assert doctor.check_llm(env)[0].status == "ok"
    assert Settings(PROVIDER="Anthropic").PROVIDER == "anthropic"  # type: ignore[call-arg]


def test_invalid_setting_is_named_without_its_value() -> None:
    check = doctor.check_llm({"API_AGENT_PORT": f"not-a-port-{SECRET}"})[0]
    assert check.status == "fail"
    assert "API_AGENT_PORT" in check.detail
    assert SECRET not in check.detail


def test_dangling_skill_link_is_a_warning(tmp_path: Path, monkeypatch) -> None:
    base = tmp_path / "skills"
    base.mkdir()
    (base / "ratatoskr").symlink_to(tmp_path / "gone")
    monkeypatch.setattr(doctor, "SKILL_DIRS", (base,))
    check = doctor.check_skill()[0]
    assert check.status == "warn" and "remove the link" in check.fix


def test_outdated_linked_skill_fix_targets_the_real_folder(tmp_path: Path, monkeypatch) -> None:
    real = tmp_path / "agents"
    target = skill.install(real)
    (target / "SKILL.md").write_text("my edits\n")
    claude = tmp_path / "claude"
    claude.mkdir()
    (claude / "ratatoskr").symlink_to(target)
    monkeypatch.setattr(doctor, "SKILL_DIRS", (claude,))
    assert f"--dest {real.resolve()}" in doctor.check_skill()[0].fix


def test_uppercase_api_type_is_reported(monkeypatch) -> None:
    monkeypatch.setattr(doctor, "_load_schema", lambda env: pytest.fail("fetched"))
    env = {"API_AGENT_DEFAULT_TARGET_URL": "https://spec.example/openapi.json"}
    check = doctor.check_schema(env, "REST", has_headers=False, offline=False)
    assert check.status == "fail" and "'rest'" in check.fix


def test_malformed_schema_result_does_not_crash(monkeypatch) -> None:
    class Done:
        stdout = "RATATOSKR_DOCTOR_SCHEMA={broken"
        returncode = 0

    monkeypatch.setattr(doctor.subprocess, "run", lambda *a, **k: Done())
    assert "failed" in (doctor._load_schema_subprocess({}) or "")


def test_instance_port_override_is_checked(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    override = _free_port()
    path = _write_instances(
        tmp_path,
        f"""
version = 1
[defaults]
provider = "anthropic"
[[instance]]
name = "api"
type = "graphql"
url = "https://gql.example/graphql"
port = {_free_port()}
env = {{ API_AGENT_PORT = "{override}" }}
""",
    )
    multi.main(["doctor", str(path), "--offline"])
    assert f":{override}" in capsys.readouterr().out


def test_hand_copied_skill_is_not_told_to_force(tmp_path: Path, monkeypatch) -> None:
    import shutil

    base = tmp_path / "skills"
    shutil.copytree(skill.skill_dir(), base / "ratatoskr")
    (base / "ratatoskr" / "SKILL.md").write_text("old\n")
    monkeypatch.setattr(doctor, "SKILL_DIRS", (base,))
    check = doctor.check_skill()[0]
    assert "--force" not in check.fix and "move or delete" in check.fix


def test_invalid_env_is_reported_in_a_fresh_process(tmp_path: Path) -> None:
    """Config builds Settings at import; doctor must report, not crash or echo the value."""
    import os
    import subprocess
    import sys

    env = {**os.environ, "API_AGENT_PORT": f"bad-{SECRET}"}
    proc = subprocess.run(
        [sys.executable, "-m", "api_agent.multi", "doctor", "--offline"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert "Traceback" not in proc.stderr, proc.stderr[-2000:]
    assert "API_AGENT_PORT" in proc.stdout
    assert SECRET not in proc.stdout + proc.stderr
    assert proc.returncode == 1


@pytest.mark.parametrize(
    ("latest", "current", "newer"),
    [("3.5.0", "3.5.0rc1", True), ("3.5.0", "3.5.0.dev3", True), ("3.4.9", "3.5.0rc1", False)],
)
def test_prereleases_compare_correctly(latest: str, current: str, newer: bool) -> None:
    assert doctor._newer(latest, current) is newer


def test_schema_target_name_is_case_insensitive(monkeypatch) -> None:
    monkeypatch.setattr(doctor, "_load_schema", lambda env: "ok")
    env = {"api_agent_default_target_url": "https://spec.example/openapi.json"}
    assert doctor.check_schema(env, "rest", has_headers=False, offline=False).status == "ok"


def test_schema_child_runs_without_the_disk_cache(monkeypatch) -> None:
    seen = {}

    class Done:
        stdout = 'RATATOSKR_DOCTOR_SCHEMA="ok"'
        returncode = 0

    def run(*args, **kwargs):
        seen.update(kwargs["env"])
        return Done()

    monkeypatch.setattr(doctor.subprocess, "run", run)
    doctor._load_schema_subprocess({"API_AGENT_SCHEMA_CACHE_DIR": "/var/cache/x"})
    assert seen["API_AGENT_SCHEMA_CACHE_DIR"] == ""


def test_link_to_a_differently_named_folder_is_told_to_relink(tmp_path: Path, monkeypatch) -> None:
    import shutil

    real = tmp_path / "dotfiles" / "ratatoskr-skill"
    shutil.copytree(skill.install(tmp_path / "staging"), real)
    (real / "SKILL.md").write_text("old\n")
    record = json.loads((real / skill.RECORD).read_text())
    record["files"] = skill._files(real)
    (real / skill.RECORD).write_text(json.dumps(record))
    base = tmp_path / "claude"
    base.mkdir()
    (base / "ratatoskr").symlink_to(real)
    monkeypatch.setattr(doctor, "SKILL_DIRS", (base,))
    assert "re-link" in doctor.check_skill()[0].fix


def test_unknown_api_type_fails() -> None:
    env = {"API_AGENT_DEFAULT_TARGET_URL": "https://x.example/openapi.json"}
    assert doctor.check_schema(env, "openapi", has_headers=False, offline=False).status == "fail"


def test_host_that_is_not_local_is_not_called_busy() -> None:
    check = doctor.check_port("192.0.2.7", _free_port())  # TEST-NET-1, never local
    assert check.status == "fail" and "not an address" in check.detail


def test_render_shows_the_squirrel_in_a_colour_terminal(monkeypatch) -> None:
    for var in ("TERM_PROGRAM", "TERM", "KITTY_WINDOW_ID", "LC_TERMINAL"):
        monkeypatch.delenv(var, raising=False)
    import io

    from rich.console import Console

    buf = io.StringIO()
    console = Console(
        file=buf, force_terminal=True, color_system="truecolor", width=100, highlight=False
    )
    doctor.render([doctor.Section("Install", [Check("ok", "Python", "3.11")])], console)
    out = buf.getvalue()
    assert any(ch in out for ch in "▘▝▀▖▌▞▛▗▚▐▜▄▙▟█")
    assert "ratatoskr doctor" in out and skill.package_version() in out
    assert doctor.DOCS_URL in out
    assert "1 ok" in out


def test_render_stays_plain_when_piped() -> None:
    import io

    from rich.console import Console

    buf = io.StringIO()
    doctor.render([], Console(file=buf, width=100, highlight=False))
    out = buf.getvalue()
    assert not any(ch in out for ch in "▘▝▀▖▌▞▛▗▚▐▜▄▙▟█")
    assert f"ratatoskr doctor  {skill.package_version()}  {doctor.DOCS_URL}" in out
