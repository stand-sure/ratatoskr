"""ratatoskr-multi: run several single-API ratatoskr instances from one TOML file.

Each instance is a separate ``python -m api_agent`` process configured purely
through environment variables (DEFAULT_TARGET_URL & co), so each one holds only
its own API's credentials and exposes a plain URL to MCP clients — no secrets in
client config.

    ratatoskr-multi validate instances.toml
    ratatoskr-multi up instances.toml            # fnox exec -- ratatoskr-multi up ...
    ratatoskr-multi mcp-config instances.toml [--format json|claude]
    ratatoskr-multi schema                       # JSON Schema for the file
    ratatoskr-multi skill install [--dest DIR]   # agent skill -> ~/.agents/skills

``${VAR}`` in string values is filled from the launcher's own environment
(operator-controlled) at ``up`` time; an undefined variable is an error. This is
unrelated to the client-header ``${NAME}`` placeholders
(API_AGENT_HEADER_ENV_INTERPOLATION), which the instances do not enable.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import threading
import time
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import skill
from .netcheck import is_private_ip

FORMAT_VERSION = 1
API_TYPES = ("graphql", "rest", "grpc", "mcp")
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
DEFAULT_HOST = "127.0.0.1"
DEFAULT_BASE_PORT = 3941
DEFAULT_STATE_DIR = "~/.cache/ratatoskr/instances"

_STR = {"type": "string"}
_STR_MAP = {"type": "object", "additionalProperties": {"type": "string"}}
_STR_LIST = {"type": "array", "items": {"type": "string"}}
_PORT = {"type": "integer", "minimum": 1, "maximum": 65535}

SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://github.com/stand-sure/ratatoskr/samples/ratatoskr-instances.schema.json",
    "title": "ratatoskr-multi instances file",
    "description": "Several single-API ratatoskr instances. ${VAR} in strings is filled from "
    "the launcher's environment at start-up.",
    "type": "object",
    "required": ["version", "instance"],
    "additionalProperties": False,
    "properties": {
        "version": {"const": FORMAT_VERSION},
        "defaults": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "host": {**_STR, "default": DEFAULT_HOST, "description": "Bind address."},
                "base_port": {**_PORT, "default": DEFAULT_BASE_PORT},
                "provider": {"enum": ["openai", "anthropic", "openai-compat"]},
                "model": _STR,
                "state_dir": {**_STR, "default": DEFAULT_STATE_DIR},
                "env": {**_STR_MAP, "description": "Extra API_AGENT_* env for every instance."},
            },
        },
        "instance": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["name", "type", "url"],
                "additionalProperties": False,
                "properties": {
                    "name": {**_STR, "pattern": NAME_RE.pattern},
                    "title": {**_STR, "description": "MCP server name (default: name)."},
                    "type": {"enum": list(API_TYPES)},
                    "url": {**_STR, "description": "GraphQL endpoint, OpenAPI spec URL, ..."},
                    "base_url": {**_STR, "description": "REST API base URL if not the spec's."},
                    "headers": {**_STR_MAP, "description": "Headers sent to the target API."},
                    "allow_endpoints": {**_STR_LIST, "description": "Endpoint allowlist globs."},
                    "allowed_hosts": {
                        **_STR_LIST,
                        "description": "Extra target hosts (url/base_url hosts are implied).",
                    },
                    "port": {**_PORT, "description": "Default: base_port + position."},
                    "env": _STR_MAP,
                },
            },
        },
    },
}


class ConfigError(ValueError):
    """The instances file is invalid; message lists every problem."""


@dataclass
class Instance:
    name: str
    type: str
    url: str
    port: int
    title: str = ""
    base_url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    allow_endpoints: list[str] = field(default_factory=list)
    allowed_hosts: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)


@dataclass
class Config:
    host: str
    state_dir: str
    instances: list[Instance]
    provider: str = ""
    model: str = ""
    env: dict[str, str] = field(default_factory=dict)


# --- loading & validation ----------------------------------------------------


def _check_keys(obj: dict, allowed: dict, where: str, errors: list[str]) -> None:
    for key in obj:
        if key not in allowed:
            errors.append(f"{where}: unknown key '{key}'")


def _str_map(value: Any, where: str, errors: list[str], env_keys: bool = False) -> dict:
    if not isinstance(value, dict) or not all(isinstance(v, str) for v in value.values()):
        errors.append(f"{where}: must be a table of strings")
        return {}
    if env_keys:
        for key in value:
            if not ENV_KEY_RE.match(key):
                errors.append(f"{where}: invalid env var name '{key}'")
    return dict(value)


def _str_list(value: Any, where: str, errors: list[str]) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        errors.append(f"{where}: must be a list of strings")
        return []
    return list(value)


def parse_config(data: dict[str, Any]) -> Config:
    """Validate a parsed TOML document; raise ConfigError listing every problem."""
    errors: list[str] = []
    _check_keys(data, SCHEMA["properties"], "file", errors)
    if data.get("version") != FORMAT_VERSION:
        errors.append(f"file: 'version' must be {FORMAT_VERSION}")

    d = data.get("defaults", {})
    if not isinstance(d, dict):
        errors.append("defaults: must be a table")
        d = {}
    _check_keys(d, SCHEMA["properties"]["defaults"]["properties"], "defaults", errors)
    host = d.get("host", DEFAULT_HOST)
    base_port = d.get("base_port", DEFAULT_BASE_PORT)
    if not isinstance(base_port, int) or not 1 <= base_port <= 65535:
        errors.append("defaults.base_port: must be an integer 1-65535")
        base_port = DEFAULT_BASE_PORT
    provider = d.get("provider", "")
    if provider and provider not in ("openai", "anthropic", "openai-compat"):
        errors.append(f"defaults.provider: unknown provider '{provider}'")
    defaults_env = _str_map(d.get("env", {}), "defaults.env", errors, env_keys=True)

    raw_instances = data.get("instance")
    if not isinstance(raw_instances, list) or not raw_instances:
        errors.append("file: needs at least one [[instance]]")
        raw_instances = []

    instances: list[Instance] = []
    item_schema = SCHEMA["properties"]["instance"]["items"]
    for i, raw in enumerate(raw_instances):
        where = f"instance[{i}]"
        if not isinstance(raw, dict):
            errors.append(f"{where}: must be a table")
            continue
        _check_keys(raw, item_schema["properties"], where, errors)
        name = raw.get("name", "")
        if isinstance(name, str) and name:
            where = f"instance '{name}'"
        if not isinstance(name, str) or not NAME_RE.match(name):
            errors.append(f"{where}: 'name' must match {NAME_RE.pattern}")
        api_type = raw.get("type")
        if api_type not in API_TYPES:
            errors.append(f"{where}: 'type' must be one of {', '.join(API_TYPES)}")
        url = raw.get("url")
        if not isinstance(url, str) or not url:
            errors.append(f"{where}: 'url' is required")
        port = raw.get("port", base_port + i)
        if not isinstance(port, int) or not 1 <= port <= 65535:
            errors.append(f"{where}: 'port' must be an integer 1-65535")
        instances.append(
            Instance(
                name=str(name),
                type=str(api_type),
                url=str(url or ""),
                port=port if isinstance(port, int) else 0,
                title=str(raw.get("title", "")),
                base_url=str(raw.get("base_url", "")),
                headers=_str_map(raw.get("headers", {}), f"{where}.headers", errors),
                allow_endpoints=_str_list(
                    raw.get("allow_endpoints", []), f"{where}.allow_endpoints", errors
                ),
                allowed_hosts=_str_list(
                    raw.get("allowed_hosts", []), f"{where}.allowed_hosts", errors
                ),
                env=_str_map(raw.get("env", {}), f"{where}.env", errors, env_keys=True),
            )
        )

    for label, values in (
        ("name", [i.name for i in instances]),
        ("port", [str(i.port) for i in instances]),
    ):
        dupes = sorted({v for v in values if values.count(v) > 1})
        if dupes:
            errors.append(f"file: duplicate instance {label}(s): {', '.join(dupes)}")

    if errors:
        raise ConfigError("\n".join(errors))
    return Config(
        host=str(host),
        state_dir=str(d.get("state_dir", DEFAULT_STATE_DIR)),
        instances=instances,
        provider=str(provider),
        model=str(d.get("model", "")),
        env=defaults_env,
    )


def load_config(path: str | Path) -> Config:
    with open(path, "rb") as f:
        try:
            data = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f"{path}: {e}") from None
    return parse_config(data)


# --- per-instance environment ------------------------------------------------


def _expand(value: str, environ: dict[str, str], missing: set[str]) -> str:
    def sub(m: re.Match[str]) -> str:
        if m.group(1) in environ:
            return environ[m.group(1)]
        missing.add(m.group(1))
        return m.group(0)

    return VAR_RE.sub(sub, value)


def _host_of(url: str) -> str:
    parsed = urlparse(url)
    return "" if parsed.scheme == "mcp" else (parsed.hostname or "").lower()


def instance_env(cfg: Config, inst: Instance, environ: dict[str, str]) -> dict[str, str]:
    """API_AGENT_* variables for one instance (operator ${VAR}s expanded)."""
    missing: set[str] = set()

    def x(v: str) -> str:
        return _expand(v, environ, missing)

    url, base_url = x(inst.url), x(inst.base_url)
    hosts = [_host_of(url), _host_of(base_url), *(h.lower() for h in inst.allowed_hosts)]
    env = {
        "API_AGENT_HOST": cfg.host,
        "API_AGENT_PORT": str(inst.port),
        "API_AGENT_MCP_NAME": inst.title or inst.name,
        "API_AGENT_DEFAULT_TARGET_URL": url,
        "API_AGENT_DEFAULT_API_TYPE": inst.type,
        "API_AGENT_RECIPE_SQLITE_PATH": str(
            Path(cfg.state_dir).expanduser() / inst.name / "recipes.db"
        ),
        "PYTHONUNBUFFERED": "1",
    }
    allowed = ",".join(dict.fromkeys(h for h in hosts if h))
    if allowed:
        env["API_AGENT_ALLOWED_TARGET_HOSTS"] = allowed
    if base_url:
        env["API_AGENT_DEFAULT_BASE_URL"] = base_url
    if inst.headers:
        env["API_AGENT_DEFAULT_TARGET_HEADERS"] = json.dumps(
            {k: x(v) for k, v in inst.headers.items()}
        )
    if inst.allow_endpoints:
        env[f"API_AGENT_ALLOW_ENDPOINTS_{inst.type.upper()}"] = ",".join(inst.allow_endpoints)
    if cfg.provider:
        env["API_AGENT_PROVIDER"] = cfg.provider
    if cfg.model:
        env["API_AGENT_MODEL_NAME"] = cfg.model
    env.update({k: x(v) for k, v in cfg.env.items()})
    env.update({k: x(v) for k, v in inst.env.items()})
    if missing:
        raise ConfigError(
            f"instance '{inst.name}': undefined variable(s): {', '.join(sorted(missing))}"
        )
    # Instances read ./.env below real env vars (Settings env_file), so count it too.
    effective = {**_dotenv(Path(".env")), **environ, **env}
    _check_private_targets(inst.name, [_host_of(url), _host_of(base_url)], effective)
    return env


_FALSE = {"0", "off", "f", "false", "n", "no"}


def _dotenv(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    from dotenv import dotenv_values  # pydantic-settings dependency

    return {k: v for k, v in dotenv_values(path).items() if v is not None}


def _blocks_private_ips(effective: dict[str, str]) -> bool:
    """Whether an instance started with *effective* env keeps BLOCK_PRIVATE_IPS on.

    Mirrors Settings: an explicit API_AGENT_BLOCK_PRIVATE_IPS wins, else
    API_AGENT_PROFILE=local turns it off, else it is on. Keys are case-insensitive.
    """
    folded = {k.upper(): v for k, v in effective.items()}
    explicit = folded.get("API_AGENT_BLOCK_PRIVATE_IPS")
    if explicit is not None:
        return explicit.strip().lower() not in _FALSE
    return folded.get("API_AGENT_PROFILE", "").strip().lower() != "local"


def _is_private_host(host: str) -> bool:
    """Loopback/private by name or IP literal. No DNS lookup: validate stays offline."""
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return is_private_ip(ipaddress.ip_address(host))
    except ValueError:
        return False


def _check_private_targets(name: str, hosts: list[str], effective: dict[str, str]) -> None:
    if not _blocks_private_ips(effective):
        return
    for host in hosts:
        if host and _is_private_host(host):
            raise ConfigError(
                f"instance '{name}': host '{host}' is a private address, which ratatoskr "
                "blocks by default, so every query would fail. If you mean to reach it, "
                'add to this instance: env = { "API_AGENT_BLOCK_PRIVATE_IPS" = "false" }'
            )


# --- client config -----------------------------------------------------------


def client_url(cfg: Config, inst: Instance) -> str:
    host = "127.0.0.1" if cfg.host in ("0.0.0.0", "", "::") else cfg.host
    if ":" in host:
        host = f"[{host}]"
    return f"http://{host}:{inst.port}/mcp"


def mcp_config(cfg: Config) -> dict[str, Any]:
    return {
        "mcpServers": {i.name: {"type": "http", "url": client_url(cfg, i)} for i in cfg.instances}
    }


def claude_commands(cfg: Config) -> list[str]:
    return [
        f"claude mcp add --transport http {shlex.quote(i.name)} {client_url(cfg, i)}"
        for i in cfg.instances
    ]


# --- running -----------------------------------------------------------------


def _port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def _pump(name: str, stream: Any, width: int) -> None:
    for line in iter(stream.readline, ""):
        sys.stdout.write(f"[{name:<{width}}] {line}")
        sys.stdout.flush()


def _healthy(cfg: Config, inst: Instance) -> bool:
    url = client_url(cfg, inst).removesuffix("/mcp") + "/health"
    try:
        with urllib.request.urlopen(url, timeout=2) as resp:  # noqa: S310 - local URL
            return resp.status == 200
    except OSError:
        return False


def _schema_status(cfg: Config, inst: Instance) -> str | None:
    """The instance's start-up schema outcome from /ready; None if it has none."""
    url = client_url(cfg, inst).removesuffix("/mcp") + "/ready"
    try:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:  # noqa: S310 - local URL
                body = json.load(resp)
        except urllib.error.HTTPError as e:  # 503 still carries the body
            with e:
                body = json.load(e)
    except (OSError, ValueError):
        return None
    status = body.get("schema") if isinstance(body, dict) else None
    return status if isinstance(status, str) else None


def _schema_note(cfg: Config, inst: Instance) -> str | None:
    """Warning for an instance that is up but couldn't read its API's schema."""
    status = _schema_status(cfg, inst)
    if status is None or status == "ok":
        return None
    # Start-up fetches without the instance's headers; client requests send them.
    if inst.headers and status.startswith(("HTTP 401", "HTTP 403")):
        return None
    return (
        f"ratatoskr-multi: '{inst.name}' has no API schema yet: {status}. "
        "It offers no tools until the schema loads, and retries on each client request."
    )


def _stop(procs: dict[str, subprocess.Popen[str]], grace: float = 10.0) -> None:
    for p in procs.values():
        if p.poll() is None:
            p.terminate()
    deadline = time.monotonic() + grace
    for p in procs.values():
        try:
            p.wait(timeout=max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            p.kill()


def _ready_report(cfg: Config, notes: list[str | None], console: Any = None) -> None:
    """The "all instances ready" list: clickable MCP URLs in a terminal, plain text otherwise."""
    from rich.console import Console
    from rich.text import Text

    console = console or Console(stderr=True, highlight=False)
    width = max(len(i.name) for i in cfg.instances)
    from . import banner, skill

    title = Text("ratatoskr-multi: all instances ready", style="bold green")
    count = len(cfg.instances)
    detail = Text(
        f"{count} instance{'s' if count != 1 else ''}  ·  ratatoskr {skill.package_version()}"
    )
    banner.header(console, [title, detail], title)
    for inst, note in zip(cfg.instances, notes, strict=True):
        url = client_url(cfg, inst)
        mark = ("⚠", "yellow") if note else ("✓", "green")
        line = Text.assemble("  ", mark, " ", (f"{inst.name:<{width}}", "bold"), "  ")
        line.append(url, style=f"link {url}")
        console.print(line, soft_wrap=True)
    for note in notes:
        if note:
            console.print(Text(note, style="yellow"), soft_wrap=True)


def up(cfg: Config, environ: dict[str, str], startup_timeout: float = 60.0) -> int:
    """Start every instance, wait for /health, stream prefixed logs until stopped."""
    envs = {i.name: instance_env(cfg, i, environ) for i in cfg.instances}
    busy = [f"{i.name}:{i.port}" for i in cfg.instances if not _port_free(cfg.host, i.port)]
    if busy:
        print(f"ratatoskr-multi: port(s) already in use: {', '.join(busy)}", file=sys.stderr)
        return 2

    width = max(len(i.name) for i in cfg.instances)
    procs: dict[str, subprocess.Popen[str]] = {}
    stopping = threading.Event()

    def on_signal(signum: int, _frame: Any) -> None:
        stopping.set()

    previous = {s: signal.signal(s, on_signal) for s in (signal.SIGINT, signal.SIGTERM)}
    try:
        for inst in cfg.instances:
            Path(envs[inst.name]["API_AGENT_RECIPE_SQLITE_PATH"]).parent.mkdir(
                parents=True, exist_ok=True
            )
            proc = subprocess.Popen(
                [sys.executable, "-m", "api_agent"],
                env={**environ, **envs[inst.name]},
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,  # Ctrl+C goes to us; we stop children in order
            )
            procs[inst.name] = proc
            threading.Thread(
                target=_pump, args=(inst.name, proc.stdout, width), daemon=True
            ).start()

        pending = {i.name: i for i in cfg.instances}
        deadline = time.monotonic() + startup_timeout
        while pending and not stopping.is_set():
            for name, inst in list(pending.items()):
                if procs[name].poll() is not None:
                    print(f"ratatoskr-multi: '{name}' exited during start-up", file=sys.stderr)
                    return 1
                if _healthy(cfg, inst):
                    del pending[name]
            if time.monotonic() > deadline:
                print(f"ratatoskr-multi: not healthy: {', '.join(pending)}", file=sys.stderr)
                return 1
            time.sleep(0.3)

        if not stopping.is_set():
            _ready_report(cfg, [_schema_note(cfg, inst) for inst in cfg.instances])
        while not stopping.is_set():
            for name, p in procs.items():
                if p.poll() is not None:
                    print(f"ratatoskr-multi: '{name}' exited ({p.returncode})", file=sys.stderr)
                    return 1
            stopping.wait(0.5)
        return 0
    finally:
        _stop(procs)
        for s, handler in previous.items():
            signal.signal(s, handler)


# --- skill -------------------------------------------------------------------


def _skill_command(args: argparse.Namespace) -> int:
    if args.skill_cmd == "path":
        print(skill.skill_dir())
        return 0
    try:
        target = skill.install(args.dest, force=args.force)
    except (skill.SkillInstallError, OSError) as e:
        print(f"ratatoskr-multi: {e}", file=sys.stderr)
        return 2
    print(f"installed {skill.NAME} {skill.package_version()} skill: {target}")
    return 0


# --- CLI ---------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ratatoskr-multi", description=__doc__.split("\n")[0])
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {skill.package_version()}"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name, help_ in (
        ("validate", "check the instances file"),
        ("up", "start all instances"),
        ("mcp-config", "print MCP client config"),
    ):
        p = sub.add_parser(name, help=help_)
        p.add_argument("file")
        if name == "mcp-config":
            p.add_argument("--format", choices=("json", "claude"), default="json")
        if name == "up":
            p.add_argument("--startup-timeout", type=float, default=60.0)
    sub.add_parser("schema", help="print the JSON Schema for the instances file")
    doc = sub.add_parser(
        "doctor",
        help="check the install, LLM keys, ports and schemas (of an instances file, if given)",
    )
    doc.add_argument("file", nargs="?", help="instances file; without it, checks api-agent's env")
    doc.add_argument("--offline", action="store_true", help="skip PyPI and schema fetches")
    sk = sub.add_parser("skill", help="the bundled agent skill for using ratatoskr")
    sk_sub = sk.add_subparsers(dest="skill_cmd", required=True)
    sk_sub.add_parser("path", help="print where the skill is in this package")
    sk_inst = sk_sub.add_parser("install", help="copy the skill into an agent skills directory")
    sk_inst.add_argument(
        "--dest",
        default=skill.DEFAULT_DEST,
        help=f"skills directory (default {skill.DEFAULT_DEST}; Claude Code reads ~/.claude/skills)",
    )
    sk_inst.add_argument("--force", action="store_true", help="replace a copy you have edited")
    args = parser.parse_args(argv)

    if args.cmd == "schema":
        print(json.dumps(SCHEMA, indent=2))
        return 0
    if args.cmd == "skill":
        return _skill_command(args)
    if args.cmd == "doctor":
        from . import doctor

        return doctor.main(args.file, args.offline)
    try:
        cfg = load_config(args.file)
        if args.cmd == "validate":
            for inst in cfg.instances:
                instance_env(cfg, inst, dict(os.environ))
            print(f"ok: {len(cfg.instances)} instance(s)")
            return 0
        if args.cmd == "mcp-config":
            if args.format == "claude":
                print("\n".join(claude_commands(cfg)))
            else:
                print(json.dumps(mcp_config(cfg), indent=2))
            return 0
        return up(cfg, dict(os.environ), args.startup_timeout)
    except (ConfigError, OSError) as e:
        print(f"ratatoskr-multi: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
