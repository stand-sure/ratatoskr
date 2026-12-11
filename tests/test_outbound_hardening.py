"""Outbound response caps and browser-origin rejection (ported from upstream 4a3a1ca)."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from starlette.testclient import TestClient

from api_agent.config import settings
from api_agent.utils.http import ResponseLimitError, bounded_request


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# --- response size / total time ---------------------------------------------


@pytest.mark.asyncio
async def test_small_response_passes_through() -> None:
    async with _client(lambda r: httpx.Response(200, json={"ok": True})) as c:
        resp = await bounded_request(c, "GET", "https://api.example.com/x")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    assert resp.headers["content-type"] == "application/json"


@pytest.mark.asyncio
async def test_oversized_body_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "HTTP_MAX_RESPONSE_BYTES", 1000)

    async def stream():
        for _ in range(10):
            yield b"x" * 500

    async with _client(lambda r: httpx.Response(200, content=stream())) as c:
        with pytest.raises(ResponseLimitError, match="1000 bytes"):
            await bounded_request(c, "GET", "https://api.example.com/big")


@pytest.mark.asyncio
async def test_declared_oversized_length_rejected_early(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "HTTP_MAX_RESPONSE_BYTES", 1000)
    resp = httpx.Response(200, headers={"content-length": "999999"}, content=b"")
    async with _client(lambda r: resp) as c:
        with pytest.raises(ResponseLimitError):
            await bounded_request(c, "GET", "https://api.example.com/big")


@pytest.mark.asyncio
async def test_total_time_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "HTTP_TOTAL_TIMEOUT", 0.2)

    async def slow():
        for _ in range(50):
            await asyncio.sleep(0.05)
            yield b"x"

    async with _client(lambda r: httpx.Response(200, content=slow())) as c:
        with pytest.raises(ResponseLimitError, match="0.2s"):
            await bounded_request(c, "GET", "https://api.example.com/slow")


@pytest.mark.asyncio
async def test_rest_client_reports_limit_as_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from api_agent.rest import client as rest_client

    monkeypatch.setattr(settings, "HTTP_MAX_RESPONSE_BYTES", 10)

    async def fake_get_http_client(url: str) -> httpx.AsyncClient:
        return _client(lambda r: httpx.Response(200, json={"data": "x" * 100}))

    monkeypatch.setattr(rest_client.pool, "get_http_client", fake_get_http_client)
    result = await rest_client.execute_request(
        "GET", "/x", base_url="https://api.example.com", endpoint_allowlist=None
    )
    assert result["success"] is False
    assert "exceeds" in result["error"]


# --- CORS / Origin guard -----------------------------------------------------


def _app_client(monkeypatch: pytest.MonkeyPatch, origins: str) -> TestClient:
    monkeypatch.setattr(settings, "CORS_ALLOWED_ORIGINS", origins)
    from api_agent.__main__ import create_app

    return TestClient(create_app())


def test_default_cors_is_empty() -> None:
    from api_agent.config import Settings

    assert Settings().CORS_ALLOWED_ORIGINS == ""


def test_browser_origin_rejected_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    c = _app_client(monkeypatch, "")
    assert c.get("/health", headers={"Origin": "https://evil.example"}).status_code == 403


def test_non_browser_request_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    c = _app_client(monkeypatch, "")
    assert c.get("/health").status_code == 200


def test_listed_origin_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    c = _app_client(monkeypatch, "https://app.example.com, https://other.example.com")
    resp = c.get("/health", headers={"Origin": "https://app.example.com"})
    assert resp.status_code == 200
    assert resp.headers["access-control-allow-origin"] == "https://app.example.com"
    assert c.get("/health", headers={"Origin": "https://evil.example"}).status_code == 403


def test_wildcard_still_allows_any(monkeypatch: pytest.MonkeyPatch) -> None:
    c = _app_client(monkeypatch, "*")
    assert c.get("/health", headers={"Origin": "https://evil.example"}).status_code == 200
