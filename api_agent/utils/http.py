"""Outbound HTTP with response-size and total-time limits.

httpx's timeout is per phase (connect, read between chunks), so a server that
trickles bytes or streams an unbounded body could hold a request and its memory
indefinitely. Every outbound call goes through ``bounded_request`` instead.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from ..config import settings

# The body is returned already decoded; these would describe the wire form.
_DROP_HEADERS = {"content-encoding", "content-length", "transfer-encoding"}


class ResponseLimitError(ValueError):
    """A response exceeded HTTP_MAX_RESPONSE_BYTES or HTTP_TOTAL_TIMEOUT."""


async def bounded_request(
    client: httpx.AsyncClient, method: str, url: str, **kwargs: Any
) -> httpx.Response:
    """Send one request and return a fully read response, or raise ResponseLimitError."""
    limit = settings.HTTP_MAX_RESPONSE_BYTES
    total = settings.HTTP_TOTAL_TIMEOUT
    body = bytearray()
    try:
        async with asyncio.timeout(total):
            async with client.stream(method, url, **kwargs) as resp:
                declared = resp.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > limit:
                    raise ResponseLimitError(f"Response exceeds {limit} bytes")
                async for chunk in resp.aiter_bytes():
                    body += chunk
                    if len(body) > limit:
                        raise ResponseLimitError(f"Response exceeds {limit} bytes")
    except TimeoutError:
        raise ResponseLimitError(f"Request exceeded {total}s total time") from None

    headers = [(k, v) for k, v in resp.headers.multi_items() if k.lower() not in _DROP_HEADERS]
    return httpx.Response(
        resp.status_code, headers=headers, content=bytes(body), request=resp.request
    )
