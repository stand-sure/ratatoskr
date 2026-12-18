"""ratatoskr-multi: instances file validation, env mapping, client config, real run."""

from __future__ import annotations

import json
import os
import queue
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from api_agent import multi
from api_agent.multi import ConfigError, parse_config

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _no_dotenv(tmp_path: Path, monkeypatch) -> None:
    """Run from an empty dir: instance_env reads ./.env, which must not leak in."""
    monkeypatch.chdir(tmp_path)


def _cfg(**extra) -> dict:
    data = {
        "version": 1,
        "instance": [{"name": "swapi", "type": "graphql", "url": "https://swapi.example/graphql"}],
    }
    data.update(extra)
    return data


# --- validation ---------------------------------------------------------------


def test_minimal_config_defaults() -> None:
    cfg = parse_config(_cfg())
    assert cfg.host == "127.0.0.1"
    assert cfg.instances[0].port == 3941


def test_ports_follow_base_port() -> None:
    data = _cfg(defaults={"base_port": 5000})
    data["instance"].append({"name": "b", "type": "rest", "url": "https://b.example/spec.json"})
    assert [i.port for i in parse_config(data).instances] == [5000, 5001]


def test_reports_every_problem_at_once() -> None:
    data = {
        "version": 2,
        "bogus": 1,
        "instance": [
            {"name": "Bad Name", "type": "soap", "url": ""},
            {"name": "x", "type": "rest", "url": "u", "port": 3942, "extra": True},
            {"name": "x", "type": "rest", "url": "u", "port": 3942},
        ],
    }
    with pytest.raises(ConfigError) as e:
        parse_config(data)
    msg = str(e.value)
    for needle in (
        "'version' must be 1",
        "unknown key 'bogus'",
        "'name' must match",
        "'type' must be one of",
        "'url' is required",
        "unknown key 'extra'",
        "duplicate instance name(s): x",
        "duplicate instance port(s): 3942",
    ):
        assert needle in msg


def test_sample_file_is_valid() -> None:
    cfg = multi.load_config(REPO / "samples" / "demo-instances.toml")
    assert [i.name for i in cfg.instances] == ["starwars", "dadjokes", "nasa"]


def test_committed_schema_matches_code() -> None:
    committed = json.loads((REPO / "samples" / "ratatoskr-instances.schema.json").read_text())
    assert committed == multi.SCHEMA


# --- env mapping ----------------------------------------------------------------


def test_instance_env_mapping(tmp_path: Path) -> None:
    data = _cfg(defaults={"provider": "anthropic", "state_dir": str(tmp_path), "env": {"A": "1"}})
    data["instance"][0].update(
        title="Star Wars",
        headers={"Authorization": "Bearer ${TOKEN}"},
        allow_endpoints=["Query.person*", "Query.allPeople"],
        allowed_hosts=["cdn.example"],
        env={"A": "2"},
    )
    cfg = parse_config(data)
    env = multi.instance_env(cfg, cfg.instances[0], {"TOKEN": "s3cret"})
    assert env["API_AGENT_HOST"] == "127.0.0.1"
    assert env["API_AGENT_PORT"] == "3941"
    assert env["API_AGENT_MCP_NAME"] == "Star Wars"
    assert env["API_AGENT_DEFAULT_TARGET_URL"] == "https://swapi.example/graphql"
    assert env["API_AGENT_DEFAULT_API_TYPE"] == "graphql"
    assert json.loads(env["API_AGENT_DEFAULT_TARGET_HEADERS"]) == {"Authorization": "Bearer s3cret"}
    assert env["API_AGENT_ALLOWED_TARGET_HOSTS"] == "swapi.example,cdn.example"
    assert env["API_AGENT_ALLOW_ENDPOINTS_GRAPHQL"] == "Query.person*,Query.allPeople"
    assert env["API_AGENT_RECIPE_SQLITE_PATH"] == str(tmp_path / "swapi" / "recipes.db")
    assert env["API_AGENT_PROVIDER"] == "anthropic"
    assert env["A"] == "2"  # instance env wins over defaults
    assert "API_AGENT_HEADER_ENV_INTERPOLATION" not in env


def test_rest_base_url_host_is_allowed() -> None:
    data = _cfg()
    data["instance"][0].update(
        type="rest", url="https://raw.example/spec.yaml", base_url="https://api.example/v1"
    )
    cfg = parse_config(data)
    env = multi.instance_env(cfg, cfg.instances[0], {})
    assert env["API_AGENT_ALLOWED_TARGET_HOSTS"] == "raw.example,api.example"
    assert env["API_AGENT_DEFAULT_BASE_URL"] == "https://api.example/v1"


def test_undefined_variable_is_an_error() -> None:
    data = _cfg()
    data["instance"][0]["headers"] = {"Authorization": "Bearer ${NOPE}"}
    cfg = parse_config(data)
    with pytest.raises(ConfigError, match="undefined variable.*NOPE"):
        multi.instance_env(cfg, cfg.instances[0], {})


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:5082/openapi.json",
        "http://app.localhost/graphql",
        "http://127.0.0.1:8080/graphql",
        "http://10.1.2.3/graphql",
        "http://192.168.1.20/graphql",
        "http://[::1]:8080/graphql",
        "http://[::ffff:10.0.0.1]/graphql",
        "grpc://localhost:50051",
    ],
)
def test_private_target_needs_opt_in(url: str) -> None:
    data = _cfg()
    data["instance"][0].update(url=url, type="grpc" if url.startswith("grpc") else "graphql")
    cfg = parse_config(data)
    with pytest.raises(ConfigError, match=r"private address.*API_AGENT_BLOCK_PRIVATE_IPS"):
        multi.instance_env(cfg, cfg.instances[0], {})


def test_private_base_url_needs_opt_in() -> None:
    data = _cfg()
    data["instance"][0].update(
        type="rest", url="https://raw.example/spec.yaml", base_url="http://localhost:8000"
    )
    cfg = parse_config(data)
    with pytest.raises(ConfigError, match="'localhost' is a private address"):
        multi.instance_env(cfg, cfg.instances[0], {})


def test_private_host_from_variable_needs_opt_in() -> None:
    data = _cfg()
    data["instance"][0]["url"] = "${API_URL}"
    cfg = parse_config(data)
    with pytest.raises(ConfigError, match="private address"):
        multi.instance_env(cfg, cfg.instances[0], {"API_URL": "http://127.0.0.1/graphql"})


@pytest.mark.parametrize(
    ("defaults_env", "instance_env", "environ"),
    [
        ({}, {"API_AGENT_BLOCK_PRIVATE_IPS": "false"}, {}),
        ({"API_AGENT_BLOCK_PRIVATE_IPS": "0"}, {}, {}),
        ({}, {"API_AGENT_PROFILE": "local"}, {}),
        ({"API_AGENT_PROFILE": " Local "}, {}, {}),
        ({}, {}, {"API_AGENT_BLOCK_PRIVATE_IPS": "false"}),
        ({}, {}, {"API_AGENT_PROFILE": "local"}),
    ],
)
def test_private_target_allowed_with_opt_in(
    defaults_env: dict, instance_env: dict, environ: dict
) -> None:
    data = _cfg(defaults={"env": defaults_env})
    data["instance"][0].update(url="http://localhost:5082/graphql", env=instance_env)
    cfg = parse_config(data)
    env = multi.instance_env(cfg, cfg.instances[0], environ)
    assert env["API_AGENT_ALLOWED_TARGET_HOSTS"] == "localhost"


def test_private_target_allowed_by_dotenv(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("API_AGENT_BLOCK_PRIVATE_IPS=false\n")
    data = _cfg()
    data["instance"][0]["url"] = "http://localhost/graphql"
    cfg = parse_config(data)
    multi.instance_env(cfg, cfg.instances[0], {})
    # a real env var still wins over .env
    with pytest.raises(ConfigError, match="private address"):
        multi.instance_env(cfg, cfg.instances[0], {"API_AGENT_BLOCK_PRIVATE_IPS": "true"})


def test_explicit_block_beats_profile() -> None:
    data = _cfg()
    data["instance"][0].update(
        url="http://localhost/graphql",
        env={"API_AGENT_PROFILE": "local", "API_AGENT_BLOCK_PRIVATE_IPS": "true"},
    )
    cfg = parse_config(data)
    with pytest.raises(ConfigError, match="private address"):
        multi.instance_env(cfg, cfg.instances[0], {})


@pytest.mark.parametrize(
    "url",
    [
        "https://swapi.example/graphql",
        "http://8.8.8.8/graphql",
        "http://localhost.example.com/graphql",
        "mcp://some-server",
    ],
)
def test_public_and_non_network_targets_need_no_opt_in(url: str) -> None:
    data = _cfg()
    data["instance"][0].update(url=url, type="mcp" if url.startswith("mcp") else "graphql")
    cfg = parse_config(data)
    multi.instance_env(cfg, cfg.instances[0], {})


def test_validate_command_reports_private_target(tmp_path: Path, capsys) -> None:
    f = tmp_path / "instances.toml"
    f.write_text(
        'version = 1\n[[instance]]\nname = "supervisor"\ntype = "rest"\n'
        'url = "http://localhost:5082/openapi.json"\n'
    )
    assert multi.main(["validate", str(f)]) == 2
    err = capsys.readouterr().err
    assert "instance 'supervisor'" in err
    assert 'env = { "API_AGENT_BLOCK_PRIVATE_IPS" = "false" }' in err


# --- client config --------------------------------------------------------------


def test_mcp_config_and_claude_commands() -> None:
    cfg = parse_config(_cfg(defaults={"host": "0.0.0.0"}))
    assert multi.mcp_config(cfg) == {
        "mcpServers": {"swapi": {"type": "http", "url": "http://127.0.0.1:3941/mcp"}}
    }
    assert multi.claude_commands(cfg) == [
        "claude mcp add --transport http swapi http://127.0.0.1:3941/mcp"
    ]


# --- real run -------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(url: str) -> int:
    with urllib.request.urlopen(url, timeout=5) as resp:
        return resp.status


@pytest.mark.parametrize(
    ("status", "headers", "expected"),
    [
        ("connection refused", {}, "'swapi' has no API schema yet: connection refused"),
        ("HTTP 401 (check the auth headers)", {}, "HTTP 401"),
        # start-up fetches without headers; a client request sends them and may succeed
        ("HTTP 401 (check the auth headers)", {"Authorization": "x"}, None),
        ("HTTP 404", {"Authorization": "x"}, "HTTP 404"),
        ("ok", {}, None),
        (None, {}, None),
    ],
)
def test_schema_note(monkeypatch, status, headers, expected) -> None:
    data = _cfg()
    data["instance"][0]["headers"] = headers
    cfg = parse_config(data)
    monkeypatch.setattr(multi, "_schema_status", lambda _cfg, _inst: status)
    note = multi._schema_note(cfg, cfg.instances[0])
    if expected is None:
        assert note is None
    else:
        assert note is not None and expected in note


def test_ready_report_lists_full_urls_and_notes(tmp_path: Path) -> None:
    import io

    from rich.console import Console

    cfg = parse_config(
        _cfg(
            instance=[
                {"name": "a", "type": "graphql", "url": "https://a.example/graphql"},
                {"name": "long-name", "type": "rest", "url": "https://b.example/spec.json"},
            ]
        )
    )
    buf = io.StringIO()
    multi._ready_report(
        cfg,
        [None, "ratatoskr-multi: 'long-name' has no API schema yet: x"],
        Console(file=buf, width=40, highlight=False),
    )
    out = buf.getvalue()
    assert "all instances ready" in out
    for inst in cfg.instances:
        assert multi.client_url(cfg, inst) in out  # whole, even in a narrow non-terminal
    assert "has no API schema yet" in out
    assert "\x1b" not in out


def test_up_starts_and_stops_instances(tmp_path: Path) -> None:
    ports = [_free_port(), _free_port()]
    dead = "http://127.0.0.1:9/graphql"  # refused at once; start-up schema load is non-fatal
    (tmp_path / "instances.toml").write_text(
        f"""
version = 1
[defaults]
state_dir = "{tmp_path / "state"}"
env = {{ "API_AGENT_BLOCK_PRIVATE_IPS" = "false" }}
[[instance]]
name = "one"
type = "graphql"
url = "{dead}"
port = {ports[0]}
[[instance]]
name = "two"
type = "rest"
url = "{dead}"
port = {ports[1]}
"""
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("API_AGENT_")}
    env["OPENAI_API_KEY"] = "dummy"
    proc = subprocess.Popen(
        [sys.executable, "-m", "api_agent.multi", "up", "instances.toml"],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    lines: queue.Queue[str] = queue.Queue()
    stdout = proc.stdout
    assert stdout is not None
    threading.Thread(target=lambda: [lines.put(ln) for ln in stdout], daemon=True).start()
    seen: list[str] = []
    try:
        deadline = time.monotonic() + 90
        while not any("'two' has no API schema yet: connection refused" in ln for ln in seen):
            assert proc.poll() is None, "".join(seen)
            assert time.monotonic() < deadline, "".join(seen)
            try:
                seen.append(lines.get(timeout=1))
            except queue.Empty:
                pass
        assert any("all instances ready" in ln for ln in seen)
        for port in ports:
            assert _get(f"http://127.0.0.1:{port}/health") == 200
        assert any(ln.startswith("[one]") for ln in seen)
        assert any(ln.startswith("[two]") for ln in seen)

        proc.send_signal(signal.SIGINT)
        assert proc.wait(timeout=30) == 0
        for port in ports:
            with socket.socket() as s:
                assert s.connect_ex(("127.0.0.1", port)) != 0, f"port {port} still open"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_ready_report_shows_the_squirrel_in_a_colour_terminal(monkeypatch) -> None:
    for var in ("TERM_PROGRAM", "TERM", "KITTY_WINDOW_ID", "LC_TERMINAL"):
        monkeypatch.delenv(var, raising=False)
    import io

    from rich.console import Console

    cfg = parse_config(
        _cfg(instance=[{"name": "a", "type": "graphql", "url": "https://a.example/graphql"}])
    )
    buf = io.StringIO()
    console = Console(
        file=buf, force_terminal=True, color_system="truecolor", width=100, highlight=False
    )
    multi._ready_report(cfg, [None], console)
    out = buf.getvalue()
    assert any(ch in out for ch in "▘▝▀▖▌▞▛▗▚▐▜▄▙▟█")
    assert "all instances ready" in out and "1 instance " in out
    assert multi.client_url(cfg, cfg.instances[0]) in out
