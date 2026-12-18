"""``ratatoskr-multi doctor``: check an install and its configuration before running it.

Every check returns a :class:`Check`; rendering is separate, so tests look at records.
Nothing here prints a secret: keys are named by the variable that holds them, and URLs
go through :func:`safe_url` (no userinfo, query or fragment).
"""

from __future__ import annotations

import errno
import importlib
import json
import os
import socket
import subprocess
import sys
import urllib.request
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from . import skill

Status = Literal["ok", "warn", "fail", "skip"]


def safe_url(url: str) -> str:
    """Lazy: schema.load_error imports config, which raises on an invalid API_AGENT_* value."""
    from .schema.load_error import safe_url as scrub

    return scrub(url)


PYPI_JSON = "https://pypi.org/pypi/api-agent-ratatoskr/json"
DOCS_URL = "https://github.com/stand-sure/ratatoskr#readme"
SKILL_DIRS: tuple[Path, ...] = (Path("~/.agents/skills"), Path("~/.claude/skills"))
SCHEMA_TIMEOUT_S = 30.0
_PROVIDERS = ("openai", "anthropic", "openai-compat")
_SCHEMA_MARK = "RATATOSKR_DOCTOR_SCHEMA="


@dataclass(frozen=True)
class Check:
    status: Status
    title: str
    detail: str = ""
    fix: str = ""


@dataclass
class Section:
    title: str
    checks: list[Check] = field(default_factory=list)


# --- environment ---------------------------------------------------------------


def check_python() -> Check:
    version = ".".join(map(str, sys.version_info[:3]))
    if sys.version_info >= (3, 11):
        return Check("ok", "Python", version)
    return Check("fail", "Python", f"{version} is too old", "use Python 3.11 or newer")


def _pypi_latest() -> str:
    with urllib.request.urlopen(PYPI_JSON, timeout=3) as resp:  # noqa: S310 - fixed https URL
        return str(json.load(resp)["info"]["version"])


def _newer(latest: str, current: str) -> bool:
    """Whether *latest* is a later release than *current* (PEP 440, pre-releases sort first)."""
    try:
        from packaging.version import InvalidVersion, Version
    except ImportError:  # pragma: no cover - packaging comes with fastmcp
        return latest != current
    try:
        return Version(latest) > Version(current)
    except InvalidVersion:
        return False


def check_version(offline: bool) -> Check:
    current = skill.package_version()
    if offline:
        return Check("skip", "ratatoskr", f"{current} (newer release not checked: --offline)")
    try:
        latest = _pypi_latest()
    except Exception:  # noqa: BLE001 - any failure just means "couldn't check"
        return Check("warn", "ratatoskr", f"{current}; couldn't reach PyPI to look for a newer one")
    if _newer(latest, current):
        return Check(
            "warn",
            "ratatoskr",
            f"{current}; {latest} is available",
            "uv tool install api-agent-ratatoskr@latest --with toon_format",
        )
    return Check("ok", "ratatoskr", f"{current} (latest)")


def _import(name: str) -> object:
    return importlib.import_module(name)


def check_toon() -> Check:
    try:
        _import("toon_format")
    except ImportError:
        return Check(
            "warn",
            "TOON compression",
            "toon_format is not installed, so results are sent as plain JSON",
            "uv tool install api-agent-ratatoskr --with toon_format",
        )
    return Check("ok", "TOON compression", "toon_format installed")


def check_skill() -> list[Check]:
    """The agent skill in each skills directory, compared with this package's copy."""
    bundled = skill._files(skill.skill_dir())
    checks = []
    for base in SKILL_DIRS:
        link = base.expanduser() / skill.NAME
        if link.is_symlink() and not link.exists():
            checks.append(
                Check(
                    "warn",
                    "Agent skill",
                    f"{link} is a link to {link.readlink()}, which is missing",
                    f"remove the link, then: ratatoskr-multi skill install --dest {base}",
                )
            )
            continue
        if not link.exists():
            continue
        target = link.resolve()
        shown = f"{link}" + (f" -> {target}" if link.is_symlink() else "")
        # install refuses a symlink, so a linked copy is updated where it really lives
        dest = target.parent if link.is_symlink() and target.name == skill.NAME else base
        if link.is_symlink() and target.name != skill.NAME:
            relink = f"point {link} at a fresh install: ratatoskr-multi skill install, then re-link"
        else:
            relink = ""
        installed = skill._files(target)
        if installed == bundled:
            checks.append(Check("ok", "Agent skill", shown))
            continue
        try:
            record = json.loads((target / skill.RECORD).read_text())
            recorded, version = record["files"], record.get("version", "?")
        except (OSError, ValueError, KeyError, TypeError):
            recorded, version = None, "?"
        if not (target / skill.RECORD).is_file():
            checks.append(
                Check(
                    "warn",
                    "Agent skill",
                    f"{shown} was not installed by ratatoskr and differs from this release",
                    f"move or delete {target}, then: ratatoskr-multi skill install --dest {dest}",
                )
            )
            continue
        if recorded == installed:
            fix = relink or f"ratatoskr-multi skill install --dest {dest}"
            checks.append(Check("warn", "Agent skill", f"{shown} is from {version}", fix))
        else:
            fix = (
                relink or f"ratatoskr-multi skill install --dest {dest} --force (drops your edits)"
            )
            checks.append(
                Check("warn", "Agent skill", f"{shown} differs from this release (edited?)", fix)
            )
    if not checks:
        return [
            Check(
                "skip",
                "Agent skill",
                "not installed",
                "ratatoskr-multi skill install  (optional: teaches AI agents to use ratatoskr)",
            )
        ]
    return checks


# --- LLM -----------------------------------------------------------------------


@contextmanager
def _environ(env: dict[str, str]) -> Generator[None]:
    """os.environ is *env* inside the block and exactly as before after it."""
    saved = dict(os.environ)
    os.environ.clear()
    os.environ.update(env)
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(saved)


def _settings_for(env: dict[str, str]):
    with _environ(env):
        # config builds a module-level Settings on first import: let it see *env* too
        from .config import Settings

        return Settings(_env_file=None)  # type: ignore[call-arg]  # env already holds .env


def _endpoint(url: str, default: str) -> str:
    if not url:
        return default
    netloc = urlsplit(safe_url(url)).netloc
    return netloc or "(unparsable URL)"


def _source(env: dict[str, str], *names: str) -> str:
    folded = {k.upper(): v for k, v in env.items()}
    for name in names:
        if folded.get(name):
            return name
    return names[-1]


def _main_key_source(env: dict[str, str], settings, provider: str) -> str:
    if settings.API_KEY:
        return "API_AGENT_API_KEY"
    if provider == "anthropic":
        return _source(env, "API_AGENT_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY")
    return _source(env, "API_AGENT_OPENAI_API_KEY", "OPENAI_API_KEY")


def _invalid(exc: Exception) -> str:
    """Which settings are invalid and why, never the values (one may be a secret)."""
    errors = getattr(exc, "errors", None)
    if not callable(errors):
        return f"invalid: {type(exc).__name__}"
    parts = []
    for err in errors(include_input=False, include_url=False):
        name = ".".join(str(x) for x in err.get("loc", ())) or "?"
        parts.append(f"API_AGENT_{name.upper()}: {err.get('msg', 'invalid')}")
    return "invalid " + "; ".join(parts)


def check_llm(env: dict[str, str]) -> list[Check]:
    """[main LLM, schema reduction] as the server would resolve them from *env*."""
    from .llm.factory import (
        _resolve_reduction_endpoint,
        reduction_key_is_ambiguous,
        reduction_provider,
        resolve_llm_endpoint,
    )

    try:
        settings = _settings_for(env)
    except Exception as exc:  # noqa: BLE001 - pydantic ValidationError and friends
        return [Check("fail", "Settings", _invalid(exc), "fix the API_AGENT_* value named")]

    provider = settings.PROVIDER.lower()
    if provider not in _PROVIDERS:
        return [
            Check(
                "fail",
                "LLM",
                f"unknown provider '{settings.PROVIDER}'",
                f"set API_AGENT_PROVIDER to one of: {', '.join(_PROVIDERS)}",
            ),
            Check("skip", "Schema reduction", "not checked"),
        ]
    key, url = resolve_llm_endpoint(settings)
    main = _llm_check(env, settings, provider, key, url, _main_key_source)

    if not settings.SCHEMA_REDUCTION_ENABLED:
        return [main, Check("skip", "Schema reduction", "off")]
    rprov = reduction_provider(settings)
    if rprov not in _PROVIDERS:
        return [main, Check("warn", "Schema reduction", f"unknown provider '{rprov}'")]
    if reduction_key_is_ambiguous(settings):
        return [
            main,
            Check(
                "warn",
                "Schema reduction",
                f"skipped: its {rprov} key could belong to API_AGENT_BASE_URL or to {rprov}",
                "set API_AGENT_SCHEMA_REDUCTION_BASE_URL to say where the key goes",
            ),
        ]
    rkey, rurl = _resolve_reduction_endpoint(settings, rprov)
    if rprov == "openai-compat" and not rurl:
        return [
            main,
            Check(
                "warn",
                "Schema reduction",
                "skipped: openai-compat has no URL",
                "set API_AGENT_SCHEMA_REDUCTION_BASE_URL",
            ),
        ]
    if not rkey and rprov != "openai-compat":
        own = "ANTHROPIC_API_KEY" if rprov == "anthropic" else "OPENAI_API_KEY"
        return [
            main,
            Check(
                "warn",
                "Schema reduction",
                f"skipped: no {rprov} API key, so large schemas reach the LLM unreduced",
                f"set {own} or API_AGENT_SCHEMA_REDUCTION_API_KEY, "
                "or API_AGENT_SCHEMA_REDUCTION_ENABLED=false",
            ),
        ]
    model = settings.SCHEMA_REDUCTION_MODEL or "default model"
    where = _endpoint(rurl, f"{rprov} default endpoint")
    return [main, Check("ok", "Schema reduction", f"{rprov}, {model}, {where}")]


def _llm_check(
    env: dict[str, str],
    settings,
    provider: str,
    key: str,
    url: str,
    key_source: Callable[..., str],
) -> Check:
    if provider == "openai-compat":
        if not url:
            return Check(
                "fail",
                "LLM",
                "openai-compat has no URL",
                "set API_AGENT_BASE_URL (e.g. http://localhost:11434/v1 for Ollama)",
            )
        who = f"key from {key_source(env, settings, provider)}" if key else "no key"
        return Check("ok", "LLM", f"openai-compat at {_endpoint(url, '')}, {who}")
    if not key:
        own = "ANTHROPIC_API_KEY" if provider == "anthropic" else "OPENAI_API_KEY"
        other, other_key = (
            ("openai", settings.OPENAI_API_KEY)
            if provider == "anthropic"
            else ("anthropic", settings.ANTHROPIC_API_KEY)
        )
        fix = f"set {own} (or API_AGENT_API_KEY)"
        if other_key:
            fix = f"you have a key for {other}: set API_AGENT_PROVIDER={other}, or {fix}"
        return Check("fail", "LLM", f"{provider} has no API key", fix)
    source = key_source(env, settings, provider)
    where = _endpoint(url, f"{provider} default endpoint")
    return Check("ok", "LLM", f"{provider}, key from {source}, {where}")


# --- ports, state, schema ------------------------------------------------------


def _bind_error(host: str, port: int) -> OSError | None:
    """None if *host*:*port* can be bound now, else why not."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # as uvicorn does
        try:
            s.bind((host, port))
        except OSError as exc:
            return exc
    return None


def _ratatoskr_health(host: str, port: int) -> bool:
    probe = "127.0.0.1" if host in ("0.0.0.0", "") else ("[::1]" if host == "::" else host)
    if ":" in probe and not probe.startswith("["):
        probe = f"[{probe}]"
    try:
        url = f"http://{probe}:{port}/health"
        with urllib.request.urlopen(url, timeout=2) as resp:  # noqa: S310 - local URL
            return resp.status == 200 and json.load(resp).get("status") == "ok"
    except (OSError, ValueError, AttributeError):
        return False


def check_port(host: str, port: int) -> Check:
    title = f"Port {host}:{port}"
    error = _bind_error(host, port)  # once: the answer can change between two tries
    if error is None:
        return Check("ok", title, "free")
    if isinstance(error, socket.gaierror) or error.errno == errno.EADDRNOTAVAIL:
        return Check("fail", title, f"'{host}' is not an address of this machine", "fix the host")
    if error.errno == errno.EACCES:
        return Check("fail", title, "needs admin rights to listen there", "use a port above 1023")
    if _ratatoskr_health(host, port):
        return Check(
            "warn",
            title,
            "in use by a running ratatoskr, so a second one can't start",
            "stop the running one first, or this is the one you meant to check",
        )
    return Check("fail", title, "in use by another program", "free the port or choose another")


def check_state_dir(recipe_path: Path, settings=None) -> Check:
    """Whether the SQLite recipe store's folder exists or could be made, without making it."""
    if settings is not None and not (
        settings.ENABLE_RECIPES and settings.RECIPE_PERSISTENCE == "sqlite"
    ):
        return Check("skip", "Recipe store", "not stored on disk")
    folder = recipe_path.expanduser().parent
    existing = folder
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    if not existing.is_dir():
        return Check(
            "fail", "Recipe store", f"{folder}: {existing} is not a folder", "fix the path"
        )
    if not os.access(existing, os.W_OK | os.X_OK):
        return Check(
            "fail", "Recipe store", f"{folder}: {existing} is not writable", "fix permissions"
        )
    return Check(
        "ok", "Recipe store", str(folder) + ("" if folder.exists() else " (created on start)")
    )


def _load_schema_subprocess(env: dict[str, str]) -> str | None:
    """Load the schema the way the server does at start-up, in a child with *env*.

    A child gives the server's own settings (private-IP guard, allowed hosts) without
    touching this process's global settings.
    """
    code = (
        "import asyncio, json\n"
        "from api_agent.schema.startup import load_configured_schemas, schema_status\n"
        "asyncio.run(load_configured_schemas())\n"
        f"print({_SCHEMA_MARK!r} + json.dumps(schema_status()))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        # no disk cache: a cached copy would hide a broken URL, and a check writes nothing
        env={**env, "API_AGENT_LOG_FORMAT": "json", "API_AGENT_SCHEMA_CACHE_DIR": ""},
        capture_output=True,
        text=True,
        timeout=SCHEMA_TIMEOUT_S,
        check=False,
    )
    for line in reversed(proc.stdout.splitlines()):
        if line.startswith(_SCHEMA_MARK):
            try:
                value = json.loads(line.removeprefix(_SCHEMA_MARK))
            except ValueError:
                return "the check itself failed (unreadable result)"
            return value if isinstance(value, str) else None
    return f"the check itself failed (exit {proc.returncode})"


def _load_schema(env: dict[str, str]) -> str | None:
    try:
        return _load_schema_subprocess(env)
    except subprocess.TimeoutExpired:
        return f"no answer within {SCHEMA_TIMEOUT_S:.0f} s"
    except OSError as exc:
        return f"the check itself failed ({exc.strerror or exc})"


def check_schema(env: dict[str, str], api_type: str, has_headers: bool, offline: bool) -> Check:
    url = {k.upper(): v for k, v in env.items()}.get("API_AGENT_DEFAULT_TARGET_URL", "")
    if not url:
        return Check("skip", "Schema", "no target configured")
    shown = safe_url(url)
    if api_type != api_type.lower():
        return Check(
            "fail",
            "Schema",
            f"API type '{api_type}' must be lowercase, or the server won't recognise it",
            f"use '{api_type.lower()}'",
        )
    if api_type not in ("graphql", "rest", "grpc", "mcp"):
        return Check(
            "fail",
            "Schema",
            f"unknown API type '{api_type}', so every query is refused",
            "use rest, graphql, grpc or mcp",
        )
    if api_type != "rest":
        return Check("skip", "Schema", f"{shown}: {api_type} schemas load on the first query")
    if offline:
        return Check("skip", "Schema", f"{shown}: not fetched (--offline)")
    status = _load_schema(env)
    if status == "ok":
        return Check("ok", "Schema", f"{shown} loads")
    reason = status or "no schema was returned"
    if has_headers and reason.startswith(("HTTP 401", "HTTP 403")):
        return Check(
            "warn",
            "Schema",
            f"{shown}: {reason} without the instance's headers",
            "fine if the spec needs them: clients' requests send them",
        )
    return Check("fail", "Schema", f"{shown}: {reason}", "check the url and that it is reachable")


# --- the command ---------------------------------------------------------------


def _dotenv_here() -> dict[str, str]:
    from .multi import _dotenv

    return _dotenv(Path(".env"))


def environment_section(offline: bool) -> Section:
    return Section(
        "Install",
        [check_python(), check_version(offline), check_toon(), *check_skill()],
    )


def single_server_sections(environ: dict[str, str], offline: bool) -> list[Section]:
    env = {**_dotenv_here(), **environ}
    section = Section("api-agent (this environment)", check_llm(env))
    try:
        settings = _settings_for(env)
    except Exception:  # noqa: BLE001 - already reported by check_llm
        return [section]
    section.checks.append(check_port(settings.HOST, settings.PORT))
    section.checks.append(check_state_dir(_recipe_path(settings), settings))
    has_headers = bool(settings.DEFAULT_TARGET_HEADERS)
    api_type = settings.DEFAULT_API_TYPE
    if settings.DEFAULT_TARGET_URL and not api_type:
        section.checks.append(
            Check(
                "warn",
                "Schema",
                "API_AGENT_DEFAULT_API_TYPE is not set, so every client must send X-API-Type "
                "and nothing is loaded at start-up",
                "set API_AGENT_DEFAULT_API_TYPE (rest, graphql, grpc or mcp)",
            )
        )
    else:
        section.checks.append(check_schema(env, api_type, has_headers, offline))
    return [section]


def _recipe_path(settings) -> Path:
    from .recipe.sqlite_backend import SQLiteBackend

    return Path(SQLiteBackend.resolve_path(settings.RECIPE_SQLITE_PATH))


def instance_sections(file: str, environ: dict[str, str], offline: bool) -> list[Section]:
    from .multi import ConfigError, instance_env, load_config

    try:
        cfg = load_config(file)
    except (ConfigError, OSError) as exc:
        return [Section(file, [Check("fail", "Instances file", str(exc))])]
    sections = []
    for inst in cfg.instances:
        section = Section(f"{inst.name} ({inst.type})")
        sections.append(section)
        try:
            inst_env = instance_env(cfg, inst, environ)
        except ConfigError as exc:
            section.checks.append(Check("fail", "Configuration", str(exc)))
            continue
        env = {**_dotenv_here(), **environ, **inst_env}
        section.checks.extend(check_llm(env))
        try:
            inst_settings = _settings_for(env)
        except Exception:  # noqa: BLE001 - already reported by check_llm
            section.checks.append(Check("skip", "Port, recipes, schema", "settings are invalid"))
            continue
        # cfg.env / inst.env may override API_AGENT_HOST or _PORT, as they do for `up`
        section.checks.append(check_port(inst_settings.HOST, inst_settings.PORT))
        recipes = Path(inst_env["API_AGENT_RECIPE_SQLITE_PATH"])
        section.checks.append(check_state_dir(recipes, inst_settings))
        section.checks.append(check_schema(env, inst.type, bool(inst.headers), offline))
    return sections


def run(file: str | None, environ: dict[str, str], offline: bool) -> list[Section]:
    sections = [environment_section(offline)]
    if file:
        sections += instance_sections(file, environ, offline)
    else:
        sections += single_server_sections(environ, offline)
    return sections


_ICONS: dict[Status, tuple[str, str]] = {
    "ok": ("✓", "green"),
    "warn": ("⚠", "yellow"),
    "fail": ("✗", "red"),
    "skip": ("–", "dim"),
}


def render(sections: list[Section], console) -> None:
    """Print *sections*. Every detail goes through the log scrubber as a last guard."""
    from rich.text import Text

    from . import banner
    from .logging import _scrub_value

    version = skill.package_version()
    link = (DOCS_URL, f"link {DOCS_URL}")
    plain = Text.assemble(("ratatoskr doctor", "bold"), f"  {version}  ", link)
    lines = [Text("ratatoskr doctor", style="bold"), Text(version), Text.assemble(link)]
    banner.header(console, lines, plain)
    counts = {"ok": 0, "warn": 0, "fail": 0, "skip": 0}
    for section in sections:
        console.print()
        console.print(Text(section.title, style="bold"), soft_wrap=True)
        for check in section.checks:
            counts[check.status] += 1
            icon, style = _ICONS[check.status]
            line = Text.assemble("  ", (icon, style), " ", (check.title, "bold"))
            if check.detail:
                line.append(f"  {_scrub_value(check.detail)}")
            console.print(line, soft_wrap=True)
            if check.fix:
                console.print(
                    Text(f"      → {_scrub_value(check.fix)}", style="cyan"), soft_wrap=True
                )
    console.print()
    summary = f"{counts['ok']} ok, {counts['warn']} warning(s), {counts['fail']} problem(s)"
    console.print(Text(summary, style="red" if counts["fail"] else "green"), soft_wrap=True)


def main(file: str | None, offline: bool) -> int:
    from rich.console import Console

    sections = run(file, dict(os.environ), offline)
    render(sections, Console(highlight=False))
    return 1 if any(c.status == "fail" for s in sections for c in s.checks) else 0
