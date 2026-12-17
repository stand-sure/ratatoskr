"""REST API client with unsafe method blocking."""

import fnmatch
import re
from typing import Any
from urllib.parse import parse_qs, unquote, unquote_plus, urlencode, urlparse, urlunparse

import httpx
import structlog

from ..endpoint_guard import EndpointAllowlist, rest_refusal
from ..pool import pool
from ..schema.load_error import safe_url
from ..utils.http import bounded_request

logger = structlog.get_logger(__name__)

# Unsafe HTTP methods (blocked by default)
_UNSAFE_METHODS = {"POST", "PUT", "DELETE", "PATCH"}


def _redact_url(url: str) -> str:
    """Strip userinfo, fragment and query parameter values from URL for safe logging.

    Redact all query param values (not just sensitive ones) to avoid false
    negatives — any param could carry credentials or PII depending on the API.
    """
    parsed = urlparse(url)
    parsed = parsed._replace(netloc=parsed.netloc.rpartition("@")[2])
    parsed = parsed._replace(fragment="")
    if parsed.query:
        pairs = (pair.partition("=") for pair in parsed.query.split("&"))
        redacted_query = "&".join(
            # "dG9rZW4=" is a padded token, not a name
            f"{name}=[REDACTED]" if value.strip("=") else "[REDACTED]"
            for name, _, value in pairs
        )
        parsed = parsed._replace(query=redacted_query)
    return urlunparse(parsed)


def _is_path_allowed(path: str, patterns: list[str]) -> bool:
    """Check if path matches any allowed pattern (fnmatch glob)."""
    for pattern in patterns:
        if fnmatch.fnmatch(path, pattern):
            return True
    return False


def _split_param(name: str) -> tuple[str, str]:
    """(variable, "[subkey]") as PHP reads *name*: ``a.b``, ``a b`` and ``a[b`` are ``a_b``."""
    name = name.lstrip(" ").partition("\0")[0]
    head, bracket, rest = name.partition("[")
    if "]" not in rest:
        head, bracket, rest = name.replace("[", "_"), "", ""
    return re.sub(r"[ .]", "_", head), bracket + rest


def _overrides(name: str, fixed: list[tuple[str, str]]) -> bool:
    """Whether a server may take *name* for a parameter already in the base URL."""
    head, sub = _split_param(name)
    return any(head == h and (sub == s or not sub or not s) for h, s in fixed)


# A URL or host, as the target of a ?url= proxy
_FETCH_TARGET_RE = re.compile(
    r".*://|(?:[\w-]+\.)+[a-z]{2,}(?::\d+)?(?:/|$)|[\w.-]+:\d+(?:/|$)", re.IGNORECASE
)


def _routes_by_query(base_query: str) -> bool:
    """Whether *base_query* ends in a parameter that can only be waiting for the path.

    Anything else needs an explicit ``{path}``: a value like ``/QUJD`` may be a key. (A
    bare token with one ``=`` of padding looks like an empty value; write it as ``%3D``.)
    """
    name, eq, value = base_query.rpartition("&")[2].partition("=")
    is_url = "://" in (unquote(value) if name == "url" else value)
    return bool(eq) and (name == "rest_route" or value in ("", "/") or is_url)


def _route_in_query(base_query: str, path: str) -> str:
    """Put *path* at ``{path}`` as data: it can't start another parameter."""
    before, _, after = base_query.partition("{path}")
    value = path.lstrip("/")
    if _FETCH_TARGET_RE.match(unquote(before.rpartition("&")[2].partition("=")[2])):
        # A proxy decodes the value into a URL it requests: keep our escapes for that URL.
        # (Others, like WordPress, use the decoded value itself.)
        value = value.replace("%", "%25")
    value = value.replace("&", "%26").replace("+", "%2B")
    slash = "" if unquote(before).endswith("/") else "/"
    return f"{before}{slash}{value}{after}"


def _build_url(
    path: str,
    base_url: str,
    path_params: dict[str, Any] | None = None,
    query_params: dict[str, Any] | None = None,
) -> str:
    """Build full URL with path and query params.

    Args:
        path: API path (e.g., /users/{id})
        base_url: Base URL for API. Its own query string (e.g., ?api_key=...) is sent
            with every call and wins over a param of the same name in path or query_params.
            If it contains ``{path}``, or ends like a route (``_routes_by_query``), the
            path goes there.
        path_params: Values to substitute in path (e.g., {"id": "123"})
        query_params: Query string parameters (e.g., {"limit": 10})

    Returns:
        Full URL string
    """
    # Substitute path params
    if path_params:
        for key, value in path_params.items():
            # A value is data: it must not start a query or fragment.
            text = str(value).replace("?", "%3F").replace("#", "%23")
            path = path.replace(f"{{{key}}}", text)

    if not base_url:
        raise ValueError("No base URL provided")

    # If base_url is missing a scheme, default to https
    if "://" not in base_url:
        base_url = f"https://{base_url}"

    # Validate that the URL has a proper netloc (host)
    parsed = urlparse(base_url)
    if not parsed.netloc:
        raise ValueError(f"Invalid base URL (no host): {safe_url(base_url)}")

    base, _, base_query = base_url.partition("#")[0].partition("?")
    path = path.replace("'", "%27").replace('"', "%22")  # quotes end a URL in logs
    path, _, path_query = path.partition("#")[0].partition("?")
    fixed = [_split_param(name) for name in parse_qs(base_query, keep_blank_values=True)]
    call_params = {
        k: v for k, v in (query_params or {}).items() if v is not None and not _overrides(k, fixed)
    }
    path_query = "&".join(
        pair
        for pair in path_query.split("&")
        if not _overrides(unquote_plus(pair.partition("=")[0]), fixed)
    )
    if "{path}" not in base_query and _routes_by_query(base_query):
        base_query += "{path}"
    if "{path}" in base_query:
        url = f"{base}?{_route_in_query(base_query, path)}"
        base_query = ""
    else:
        url = base.rstrip("/") + "/" + path.lstrip("/")
    for query in (base_query, path_query, urlencode(call_params, doseq=True)):
        if query:
            url += ("&" if "?" in url else "?") + query

    return url


async def execute_request(
    method: str,
    path: str,
    path_params: dict[str, Any] | None = None,
    query_params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
    base_url: str = "",
    headers: dict[str, str] | None = None,
    allow_unsafe: bool = False,
    allow_unsafe_paths: list[str] | None = None,
    *,
    endpoint_allowlist: EndpointAllowlist | None,
) -> dict[str, Any]:
    """Execute REST API request. Unsafe methods blocked unless explicitly allowed.

    Args:
        method: HTTP method (GET, POST, PUT, DELETE, PATCH)
        path: API path (e.g., /users/{id})
        path_params: Values to substitute in path
        query_params: Query string parameters
        body: Request body (for POST/PUT/PATCH)
        base_url: Base URL for API (required)
        headers: Headers to send (e.g., Authorization)
        allow_unsafe: Allow all POST/PUT/DELETE/PATCH methods
        allow_unsafe_paths: Glob patterns for paths where unsafe methods are allowed
        endpoint_allowlist: (config, header) patterns from ``endpoint_guard.allowlist_for``.
            Checked against the substituted path before any request is sent. Required
            (keyword-only) so a new caller cannot silently skip it; pass None only where
            no request context exists.

    Returns:
        Dict with success/data or error
    """
    method = method.upper()

    if endpoint_allowlist is not None:
        refusal = rest_refusal(method, path, path_params, *endpoint_allowlist)
        if refusal:
            return {"success": False, "error": refusal}

    # Block unsafe methods by default
    if method in _UNSAFE_METHODS and not allow_unsafe:
        # Check if path matches allowlist
        if not allow_unsafe_paths or not _is_path_allowed(path, allow_unsafe_paths):
            return {
                "success": False,
                "error": f"{method} method not allowed (read-only mode). Use X-Allow-Unsafe-Paths header.",
            }

    try:
        url = _build_url(path, base_url, path_params, query_params)
    except ValueError as e:
        return {"success": False, "error": str(e)}

    request_headers = {"Accept": "application/json"}
    if headers:
        request_headers.update(headers)
    # Log request details without leaking header values or query param values.
    logger.info(
        "rest_request",
        method=method,
        base_url=safe_url(base_url),
        path=path.partition("?")[0],
        url=_redact_url(url),
        header_keys=sorted(request_headers.keys()),
    )

    client = await pool.get_http_client(base_url)
    try:
        if method == "GET":
            resp = await bounded_request(client, "GET", url, headers=request_headers)
        elif method in {"POST", "PUT", "PATCH"}:
            request_headers["Content-Type"] = "application/json"
            resp = await bounded_request(client, method, url, json=body, headers=request_headers)
        elif method == "DELETE":
            resp = await bounded_request(client, "DELETE", url, headers=request_headers)
        else:
            return {"success": False, "error": f"Unsupported method: {method}"}

        resp.raise_for_status()

        # Handle different content types
        content_type = resp.headers.get("content-type", "")
        if "application/json" in content_type:
            data = resp.json()
        else:
            data = resp.text

        return {"success": True, "data": data}

    except httpx.HTTPStatusError as e:
        # Try to get error body
        try:
            error_body = e.response.json()
        except Exception:
            error_body = e.response.text[:500]
        return {
            "success": False,
            "error": f"HTTP {e.response.status_code}: {error_body}",
        }
    except Exception as e:
        logger.exception("rest_api_error")
        return {"success": False, "error": str(e)}
