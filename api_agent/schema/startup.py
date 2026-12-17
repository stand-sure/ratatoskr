"""Schema startup loader — populate SCHEMA_STORE from config at boot time.

Called once during ASGI startup event. For HTTP URLs, fetches the spec
and saves to disk cache. For file paths, reads directly from disk.
gRPC targets are skipped (they require live reflection for DescriptorPool).
"""

from __future__ import annotations

import json
from typing import Any

import structlog

from ..config import settings
from ..pool import pool
from ..utils.http import bounded_request
from .load_error import describe_fetch_error, safe_url, schema_load_error, set_schema_load_error
from .spec_cache import SCHEMA_STORE

logger = structlog.get_logger(__name__)

# API types that benefit from pre-loaded schemas.
# gRPC needs live reflection for its DescriptorPool — can't pre-load.
_PRELOADABLE_TYPES = {"rest"}

# Outcome of the start-up load: "ok", why it failed, or None if nothing was preloaded.
_status: str | None = None


def schema_status() -> str | None:
    """Start-up schema outcome, for /ready. A failed load is retried on each request."""
    return _status


async def _http_fetcher(url: str) -> dict[str, Any] | str | None:
    """Fetch a spec over HTTP, parse JSON or YAML."""
    import yaml

    client = await pool.get_http_client(url)
    resp = await bounded_request(client, "GET", url)
    resp.raise_for_status()
    raw = resp.text

    if raw.strip().startswith("{"):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except (json.JSONDecodeError, ValueError):
            pass  # Fall through to YAML

    parsed = yaml.safe_load(raw)
    if isinstance(parsed, dict):
        return parsed

    # Plain text (e.g., GraphQL SDL)
    if raw.strip():
        return raw

    return None


async def load_configured_schemas() -> int:
    """Load schemas for configured targets into SCHEMA_STORE.

    Returns the number of schemas successfully loaded.
    """
    global _status
    _status = None
    set_schema_load_error("")
    target_url = settings.DEFAULT_TARGET_URL
    api_type = settings.DEFAULT_API_TYPE

    if not target_url:
        return 0

    if api_type not in _PRELOADABLE_TYPES:
        logger.debug("schema_startup_skip", api_type=api_type, reason="not preloadable")
        return 0

    try:
        result = await SCHEMA_STORE.load(target_url, fetcher=_http_fetcher)
        if isinstance(result, dict):
            _status = "ok"
        elif result is not None:
            _status = "response is not a JSON or YAML object"
        else:
            _status = schema_load_error() or "no schema was returned"
        if result is not None:
            logger.info("schema_startup_loaded", source=safe_url(target_url), api_type=api_type)
            return 1
        else:
            logger.warning("schema_startup_empty", source=safe_url(target_url))
            return 0
    except Exception as e:
        _status = describe_fetch_error(e)
        logger.warning("schema_startup_failed", source=safe_url(target_url), exc_info=True)
        return 0
