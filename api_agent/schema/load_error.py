"""Why a schema failed to load, in words that are safe to send to a client.

Loaders return an empty schema on failure; they also record a short reason here
so the caller that reports the failure can name it. Reasons never contain raw
exception text or target-supplied content: httpx errors embed the full URL, which
may hold credentials an operator filled in from ``${VAR}``.
"""

from __future__ import annotations

import hashlib
import json
import re
import socket
import ssl
from collections.abc import Iterator
from contextvars import ContextVar
from urllib.parse import urlsplit, urlunsplit

import httpx
import yaml

from ..utils.http import ResponseLimitError

_reason: ContextVar[str] = ContextVar("schema_load_error", default="")


def set_schema_load_error(reason: str) -> None:
    """Record why the current request's schema load failed ("" = it didn't)."""
    _reason.set(reason)


def schema_load_error() -> str:
    return _reason.get()


def safe_url(url: str) -> str:
    """*url* without userinfo, query or fragment, any of which may hold secrets."""
    has_scheme = "://" in url
    parts = urlsplit(url if has_scheme else f"//{url}")  # else "user:pw@host" is a path
    safe = urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], parts.path, "", ""))
    return safe if has_scheme else safe.removeprefix("//")


_DIGEST = re.compile(r"#sha256-[0-9a-f]{12}$")


def text_digest(text: str) -> str:
    return f"sha256-{hashlib.sha256(text.encode()).hexdigest()[:12]}"


def url_id(url: str) -> str:
    """*url* as a stable identifier: whatever ``safe_url`` drops becomes a digest.

    Never contains "|", which separates the URLs in a recipe's api_id.
    """
    url = url.replace("|", "%7C")
    if not any(c in url for c in "?#@") or (safe := safe_url(url)) == url:
        return url
    if _DIGEST.sub("", url) == safe:  # already an identifier
        return url
    return f"{safe}#{text_digest(url)}"


def describe_status(code: int) -> str:
    return f"HTTP {code}" + (" (check the auth headers)" if code in (401, 403) else "")


def _chain(exc: BaseException | None) -> Iterator[BaseException]:
    """*exc* and everything that caused it, looking inside exception groups."""
    seen: set[int] = set()
    todo = [exc]
    while todo:
        e = todo.pop()
        if e is None or id(e) in seen:
            continue
        seen.add(id(e))
        yield e
        todo += [e.__cause__, e.__context__]
        if isinstance(e, BaseExceptionGroup):
            todo += e.exceptions


def describe_fetch_error(exc: BaseException) -> str:
    """Short reason for a failed fetch."""
    if isinstance(exc, httpx.HTTPStatusError):
        return describe_status(exc.response.status_code)
    if isinstance(exc, ResponseLimitError):
        return str(exc)  # our own fixed wording
    if isinstance(exc, httpx.TimeoutException):
        return "timed out"
    if isinstance(exc, httpx.ConnectError):
        causes = list(_chain(exc))
        for kind, reason in (
            (ConnectionRefusedError, "connection refused"),
            (socket.gaierror, "host name not found"),
            (ssl.SSLError, "TLS error"),
        ):
            if any(isinstance(c, kind) for c in causes):
                return reason
        return "could not connect"
    if isinstance(exc, json.JSONDecodeError | yaml.YAMLError):
        return "response is not valid JSON or YAML"
    return type(exc).__name__


def needs_traceback(exc: BaseException) -> bool:
    """Whether the log needs more than ``describe_fetch_error``'s reason.

    A refused connection, timeout or HTTP status is fully explained by it; a TLS
    failure or anything unforeseen is not.
    """
    if isinstance(exc, httpx.ConnectError):
        return describe_fetch_error(exc) not in ("connection refused", "host name not found")
    return not isinstance(
        exc,
        httpx.HTTPStatusError
        | httpx.TimeoutException
        | ResponseLimitError
        | json.JSONDecodeError
        | yaml.YAMLError,
    )


def schema_failure_message(kind: str, url: str) -> str:
    """Client-facing message for a schema that didn't load."""
    reason = _reason.get() or "no schema was returned"
    return f"Failed to load {kind} schema from {safe_url(url)}: {reason}"
