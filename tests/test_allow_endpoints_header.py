"""X-Allow-Endpoints must fail closed.

Absent header        -> None   (no per-request narrowing; config ceiling still applies)
Blank header value   -> None   (treated as absent — proxies/templating send empty values)
Explicit []          -> ()     (block everything)
Malformed / not a list / any non-string entry -> () (block everything, warn)
"""

from unittest.mock import patch

import httpx
import pytest
import pytest_asyncio
from fastmcp import FastMCP
from fastmcp.tools import FunctionTool
from structlog.testing import capture_logs

from api_agent.config import settings
from api_agent.context import RequestContext, get_request_context
from api_agent.endpoint_guard import allowlist_for, rest_refusal
from api_agent.tools.execute import register_execute_tool


def _ctx_from_header(value: str | None) -> RequestContext:
    headers = {
        "x-target-url": "https://api.example.com/openapi.json",
        "x-api-type": "rest",
        "x-base-url": "https://api.example.com",
    }
    if value is not None:
        headers["x-allow-endpoints"] = value
    with (
        patch("api_agent.context.validate_target_url", side_effect=lambda url, _: url),
        patch("api_agent.context.set_request_id"),
        patch("api_agent.context.get_http_headers", return_value=headers),
    ):
        return get_request_context()


class TestParsing:
    def test_absent_is_none(self):
        assert _ctx_from_header(None).allow_endpoints is None

    @pytest.mark.parametrize("value", ["", "   "])
    def test_blank_is_none(self, value):
        assert _ctx_from_header(value).allow_endpoints is None

    def test_valid_list(self):
        assert _ctx_from_header('["GET /users/*"]').allow_endpoints == ("GET /users/*",)

    def test_explicit_empty_list_blocks_all(self):
        assert _ctx_from_header("[]").allow_endpoints == ()

    @pytest.mark.parametrize("value", ["???", "[bad", '"GET /users"', '{"a": 1}', "null", "5"])
    def test_malformed_or_non_list_blocks_all_and_warns(self, value):
        with capture_logs() as cap:
            ctx = _ctx_from_header(value)
        assert ctx.allow_endpoints == ()
        assert any(e.get("header") == "X-Allow-Endpoints" for e in cap)

    def test_non_string_entry_blocks_all(self):
        """Silently dropping bad entries would widen the list; refuse instead."""
        with capture_logs() as cap:
            ctx = _ctx_from_header('["GET /users/*", 5]')
        assert ctx.allow_endpoints == ()
        assert any(e.get("header") == "X-Allow-Endpoints" for e in cap)

    def test_dataclass_default_is_none(self):
        ctx = RequestContext(
            target_url="https://x",
            target_headers={},
            api_type="rest",
            base_url=None,
            include_result=False,
            allow_unsafe_paths=(),
            poll_paths=(),
        )
        assert ctx.allow_endpoints is None


class TestGuardSemantics:
    @pytest.fixture(autouse=True)
    def _no_config(self, monkeypatch):
        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_REST", "")

    def test_empty_header_reaches_guard_as_block_all(self):
        config, header = allowlist_for("rest", _ctx_from_header("[]"))
        assert header == ()
        assert rest_refusal("GET", "/users/1", None, config, header) is not None

    def test_absent_header_reaches_guard_as_no_constraint(self):
        config, header = allowlist_for("rest", _ctx_from_header(None))
        assert header is None
        assert rest_refusal("GET", "/users/1", None, config, header) is None


@pytest_asyncio.fixture
async def execute_fn():
    mcp = FastMCP("test")
    register_execute_tool(mcp)
    tool = await mcp.get_tool("_execute")
    assert isinstance(tool, FunctionTool)
    return tool.fn


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["[]", "not-json", '["GET /users/*", 5]'])
async def test_execute_sends_nothing_for_fail_closed_headers(execute_fn, monkeypatch, value):
    monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_REST", "")
    ctx = _ctx_from_header(value)
    monkeypatch.setattr("api_agent.tools.execute.get_request_context", lambda: ctx)
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def get_http_client(_url: str) -> httpx.AsyncClient:
        return client

    monkeypatch.setattr("api_agent.rest.client.pool.get_http_client", get_http_client)

    result = await execute_fn(method="GET", path="/users/1")

    assert result["ok"] is False
    assert sent == []
