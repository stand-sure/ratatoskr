"""Structured logging configuration using structlog.

Provides JSON output for production and colored console output for development.
Integrates with stdlib logging so third-party libraries also output structured logs.

Configure via API_AGENT_LOG_FORMAT env var: 'json' (default) or 'console'.
"""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import MutableMapping
from contextvars import ContextVar
from typing import Any

import structlog

_request_id_var: ContextVar[str] = ContextVar("request_id", default="")

_SENSITIVE_KEYS = frozenset(
    {
        "api_key",
        "api-key",
        "token",
        "password",
        "secret",
        "authorization",
        "x-api-key",
        "apikey",
        "access_token",
        "refresh_token",
    }
)

_SENSITIVE_SUBSTRINGS = ("token", "secret", "password", "auth", "credential", "bearer", "key")


def _is_sensitive_key(key: str) -> bool:
    """Check if a key matches sensitive patterns (exact or substring)."""
    lower = key.lower()
    return lower in _SENSITIVE_KEYS or any(s in lower for s in _SENSITIVE_SUBSTRINGS)


def _redact_dict(d: dict[str, Any]) -> dict[str, Any]:
    """Recursively redact sensitive keys in a dict."""
    result: dict[str, Any] = {}
    for key, value in d.items():
        if _is_sensitive_key(key):
            result[key] = "[REDACTED]"
        elif isinstance(value, dict):
            result[key] = _redact_dict(value)
        else:
            result[key] = value
    return result


def _redact_sensitive_data(
    logger: Any, method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    """Redact values for keys matching sensitive patterns (exact + substring, recursive)."""
    for key in list(event_dict.keys()):
        if _is_sensitive_key(key):
            event_dict[key] = "[REDACTED]"
        elif isinstance(event_dict[key], dict):
            event_dict[key] = _redact_dict(event_dict[key])
    return event_dict


def _add_request_id(logger: Any, method_name: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    """Bind request_id from ContextVar if available."""
    request_id = _request_id_var.get()
    if request_id:
        event_dict["request_id"] = request_id
    return event_dict


_URL_USERINFO_RE = re.compile(r"(://)[^/\s'\"?#]+@")
# A quote ends the URL unless more query text follows it directly.
_URL_QUERY_RE = re.compile(r"(://[^\s'\"?]+\?)((?:[^\s'\"]|['\"]+(?=[\w%.~-][^\s'\"]*[&=]))+)")
_ACCESS_QUERY_RE = re.compile(r"\?\S+( HTTP/)")
_REDACTED_PAIR_RE = re.compile(r"([^=]*=)?\[REDACTED\]")


def _scrub_query(match: re.Match[str]) -> str:
    # Queries _redact_url already handled keep their parameter names.
    if all(_REDACTED_PAIR_RE.fullmatch(pair) for pair in match[2].split("&")):
        return match[0]
    return f"{match[1]}[REDACTED]"


def _scrub_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _scrub_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub_value(v) for v in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = value if isinstance(value, str) else repr(value)
    if "://" not in text:
        return value
    return _URL_QUERY_RE.sub(_scrub_query, _URL_USERINFO_RE.sub(r"\1", text))


def _scrub_urls(
    logger: Any, method_name: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """Drop URL credentials and query strings from all values: ours, libraries', tracebacks."""
    for key, value in event_dict.items():
        event_dict[key] = _scrub_value(value)
    if event_dict.get("logger") == "uvicorn.access":  # a path, not a URL
        event_dict["event"] = _ACCESS_QUERY_RE.sub(r"?[REDACTED]\1", str(event_dict["event"]))
    return event_dict


def set_request_id(request_id: str) -> None:
    """Set the request_id for the current context."""
    _request_id_var.set(request_id)


def get_request_id() -> str:
    """Get the current request_id."""
    return _request_id_var.get()


def configure_logging(log_format: str = "json", debug: bool = False) -> None:
    """Configure structlog and stdlib logging integration.

    Note: ``cache_logger_on_first_use=True`` means any logger obtained via
    ``structlog.get_logger()`` before this function runs will keep its
    cached configuration.  Module-level ``logger = structlog.get_logger()``
    calls that happen at import time (before CLI overrides) will therefore
    use the *first* configuration.  Re-calling this function updates the
    stdlib handler/formatter but already-cached structlog loggers are not
    refreshed.  This is acceptable because the stdlib formatter is shared
    and controls actual output rendering.

    Args:
        log_format: 'json' for production JSON output, 'console' for colored dev output.
        debug: If True, set log level to DEBUG.
    """
    log_level = logging.DEBUG if debug else logging.INFO

    shared_processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        _add_request_id,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        _redact_sensitive_data,
    ]

    # Format tracebacks here, not in ConsoleRenderer: its default shows local variables,
    # which hold request headers and full URLs.
    renderers: list[Any] = [
        structlog.processors.format_exc_info,
        _scrub_urls,
        structlog.dev.ConsoleRenderer(exception_formatter=structlog.dev.plain_traceback)
        if log_format == "console"
        else structlog.processors.JSONRenderer(),
    ]

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            *renderers,
        ],
        foreign_pre_chain=shared_processors,
    )

    root_logger = logging.getLogger()
    root_logger.handlers.clear()

    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(formatter)
    root_logger.addHandler(handler)
    root_logger.setLevel(log_level)

    # These bring their own handlers, which would bypass the formatter's redaction
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "fastmcp"):
        library_logger = logging.getLogger(name)
        library_logger.handlers.clear()
        library_logger.propagate = True

    # Quiet down noisy third-party loggers
    for name in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(name).setLevel(logging.WARNING)
