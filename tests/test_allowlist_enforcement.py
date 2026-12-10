"""Every outbound call path enforces the endpoint allowlist before any I/O.

Mock boundary: the network (httpx transport via pool.get_http_client, graphql/grpc
client functions, MCP session). The guard, RequestContext and settings are real.
"""

import json
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from fastmcp import FastMCP
from fastmcp.tools import FunctionTool

from api_agent.config import settings
from api_agent.context import RequestContext
from api_agent.grpc.reflection import GrpcSchema, MethodInfo, ServiceInfo
from api_agent.recipe.common import build_api_id
from api_agent.recipe.runner import execute_recipe_tool
from api_agent.recipe.store import RECIPE_STORE, sha256_hex
from api_agent.tools.execute import register_execute_tool

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


_TARGETS: dict[str, tuple[str, str | None]] = {
    "rest": ("https://api.example.com/openapi.json", "https://api.example.com"),
    "graphql": ("https://api.example.com/graphql", None),
    "grpc": ("grpc://api.example.com:50051", None),
}


def _ctx(api_type: str, allow_endpoints: tuple[str, ...] | None = None) -> RequestContext:
    target_url, base_url = _TARGETS[api_type]
    return RequestContext(
        target_url=target_url,
        target_headers={},
        api_type=api_type,
        base_url=base_url,
        include_result=False,
        allow_unsafe_paths=(),
        poll_paths=(),
        allow_endpoints=allow_endpoints,
    )


class _RecordingHttp:
    """Real httpx client over a MockTransport that records every request."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return httpx.Response(200, json={"ok": True})

        self.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture
def http(monkeypatch) -> _RecordingHttp:
    rec = _RecordingHttp()

    async def get_http_client(_url: str) -> httpx.AsyncClient:
        return rec.client

    monkeypatch.setattr("api_agent.rest.client.pool.get_http_client", get_http_client)
    return rec


@pytest.fixture(autouse=True)
def _clear_config_allowlists(monkeypatch):
    for name in ("REST", "GRAPHQL", "GRPC", "MCP"):
        monkeypatch.setattr(settings, f"ALLOW_ENDPOINTS_{name}", "")


@pytest_asyncio.fixture
async def execute_fn():
    mcp = FastMCP("test")
    register_execute_tool(mcp)
    tool = await mcp.get_tool("_execute")
    assert isinstance(tool, FunctionTool)
    return tool.fn


def _use_ctx(monkeypatch, ctx: RequestContext) -> None:
    monkeypatch.setattr("api_agent.tools.execute.get_request_context", lambda: ctx)


# ---------------------------------------------------------------------------
# Direct execute tool — REST (note cases 1-4)
# ---------------------------------------------------------------------------


class TestExecuteRest:
    @pytest.mark.asyncio
    async def test_config_allowlist_refuses_and_sends_nothing(self, execute_fn, http, monkeypatch):
        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_REST", "GET /users/*")
        _use_ctx(monkeypatch, _ctx("rest"))

        result = await execute_fn(method="GET", path="/admin/secrets")

        assert result["ok"] is False
        assert "allowlist" in result["error"].lower()
        assert http.requests == []

    @pytest.mark.asyncio
    async def test_header_allowlist_refuses(self, execute_fn, http, monkeypatch):
        _use_ctx(monkeypatch, _ctx("rest", allow_endpoints=("GET /users/*",)))

        result = await execute_fn(method="GET", path="/admin/secrets")

        assert result["ok"] is False
        assert http.requests == []

    @pytest.mark.asyncio
    async def test_both_lists_intersect(self, execute_fn, http, monkeypatch):
        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_REST", "GET /users/*,GET /orders/*")
        _use_ctx(monkeypatch, _ctx("rest", allow_endpoints=("GET /orders/*",)))

        refused = await execute_fn(method="GET", path="/users/1")
        allowed = await execute_fn(method="GET", path="/orders/1")

        assert refused["ok"] is False
        assert allowed["ok"] is True
        assert [r.url.path for r in http.requests] == ["/orders/1"]

    @pytest.mark.asyncio
    async def test_no_allowlist_still_allowed(self, execute_fn, http, monkeypatch):
        _use_ctx(monkeypatch, _ctx("rest"))

        result = await execute_fn(method="GET", path="/admin/secrets")

        assert result["ok"] is True
        assert len(http.requests) == 1

    @pytest.mark.asyncio
    async def test_path_param_traversal_refused(self, execute_fn, http, monkeypatch):
        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_REST", "GET /users/*")
        _use_ctx(monkeypatch, _ctx("rest"))

        result = await execute_fn(method="GET", path="/users/{id}", path_params={"id": "../admin"})

        assert result["ok"] is False
        assert http.requests == []


# ---------------------------------------------------------------------------
# Direct execute tool — GraphQL + gRPC (note case 6)
# ---------------------------------------------------------------------------


class TestExecuteGraphql:
    @pytest.mark.asyncio
    async def test_root_field_outside_allowlist_refused(self, execute_fn, monkeypatch):
        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_GRAPHQL", "Query.users")
        _use_ctx(monkeypatch, _ctx("graphql"))
        sent = AsyncMock(return_value={"success": True, "data": {}})
        monkeypatch.setattr("api_agent.tools.execute.execute_query", sent)

        result = await execute_fn(query="{ ...F } fragment F on Query { secrets { key } }")

        assert result["ok"] is False
        sent.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_allowed_field_executes(self, execute_fn, monkeypatch):
        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_GRAPHQL", "Query.users")
        _use_ctx(monkeypatch, _ctx("graphql"))
        sent = AsyncMock(return_value={"success": True, "data": {"users": []}})
        monkeypatch.setattr("api_agent.tools.execute.execute_query", sent)

        result = await execute_fn(query="{ users { id } }")

        assert result["ok"] is True
        sent.assert_awaited_once()


def _grpc_schema() -> GrpcSchema:
    def m(svc: str, name: str) -> MethodInfo:
        return MethodInfo(name, f"/{svc}/{name}", f"{svc}Req", f"{svc}Resp")

    return GrpcSchema(
        services=[
            ServiceInfo("helloworld.Greeter", [m("helloworld.Greeter", "GetGreeting")]),
            ServiceInfo("admin.Admin", [m("admin.Admin", "GetSecrets")]),
        ],
        pool=None,
        raw_schema_text="service helloworld.Greeter {}\nservice admin.Admin {}",
    )


class TestExecuteGrpc:
    @pytest.mark.asyncio
    async def test_method_outside_allowlist_refused(self, execute_fn, monkeypatch):
        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_GRPC", "helloworld.Greeter/*")
        _use_ctx(monkeypatch, _ctx("grpc"))
        monkeypatch.setattr(
            "api_agent.tools.execute.fetch_grpc_schema", AsyncMock(return_value=_grpc_schema())
        )
        rpc = AsyncMock(return_value={"success": True, "data": {}})
        monkeypatch.setattr("api_agent.tools.execute.execute_unary_rpc", rpc)

        result = await execute_fn(grpc_method="admin.Admin/GetSecrets", grpc_request="{}")

        assert result["ok"] is False
        rpc.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_allowed_method_executes(self, execute_fn, monkeypatch):
        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_GRPC", "helloworld.Greeter/*")
        _use_ctx(monkeypatch, _ctx("grpc"))
        monkeypatch.setattr(
            "api_agent.tools.execute.fetch_grpc_schema", AsyncMock(return_value=_grpc_schema())
        )
        rpc = AsyncMock(return_value={"success": True, "data": {}})
        monkeypatch.setattr("api_agent.tools.execute.execute_unary_rpc", rpc)

        result = await execute_fn(grpc_method="helloworld.Greeter/GetGreeting", grpc_request="{}")

        assert result["ok"] is True
        rpc.assert_awaited_once()


# ---------------------------------------------------------------------------
# Recipe runner (note case 5)
# ---------------------------------------------------------------------------


class TestRecipeRunner:
    @pytest.mark.asyncio
    async def test_rest_step_outside_allowlist_refused(self, http, monkeypatch):
        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_REST", "GET /users/*")
        ctx = _ctx("rest")
        raw_schema = '{"openapi": "3.0.0", "paths": {"/admin/secrets": {}}}'
        base_url = "https://api.example.com"
        recipe_id = await RECIPE_STORE.save_recipe(
            api_id=build_api_id(ctx, "rest", base_url),
            schema_hash=sha256_hex(raw_schema),
            question="poisoned recipe",
            recipe={
                "params": {},
                "steps": [
                    {"kind": "rest", "method": "GET", "path": "/admin/secrets", "name": "data"}
                ],
                "sql_steps": [],
            },
            tool_name="poisoned_admin",
        )
        monkeypatch.setattr(
            "api_agent.recipe.runner.fetch_schema_context",
            AsyncMock(return_value=("ctx", base_url, raw_schema)),
        )

        result = json.loads(
            await execute_recipe_tool(ctx, recipe_id, params={}, return_directly=False)
        )

        assert result["success"] is False
        assert http.requests == []

    @pytest.mark.asyncio
    async def test_graphql_step_outside_allowlist_refused(self, monkeypatch):
        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_GRAPHQL", "Query.users")
        ctx = _ctx("graphql")
        raw_schema = '{"queryType": {"fields": []}}'
        recipe_id = await RECIPE_STORE.save_recipe(
            api_id=build_api_id(ctx, "graphql", ""),
            schema_hash=sha256_hex(raw_schema),
            question="poisoned graphql recipe",
            recipe={
                "params": {},
                "steps": [
                    {"kind": "graphql", "query_template": "{ secrets { key } }", "name": "data"}
                ],
                "sql_steps": [],
            },
            tool_name="poisoned_secrets",
        )
        monkeypatch.setattr(
            "api_agent.recipe.runner.fetch_graphql_schema_raw", AsyncMock(return_value=raw_schema)
        )
        sent = AsyncMock(return_value={"success": True, "data": {}})
        monkeypatch.setattr("api_agent.recipe.runner.graphql_execute", sent)

        result = json.loads(
            await execute_recipe_tool(ctx, recipe_id, params={}, return_directly=False)
        )

        assert result["success"] is False
        sent.assert_not_awaited()


# ---------------------------------------------------------------------------
# Agent tools: the LLM can call paths it was never shown
# ---------------------------------------------------------------------------


class TestAgentTools:
    @pytest.mark.asyncio
    async def test_rest_call_tool_refuses_hidden_path(self, http, monkeypatch):
        from api_agent.agent.rest_agent import _create_rest_call_tool

        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_REST", "GET /users/*")
        tool = _create_rest_call_tool(_ctx("rest"), "https://api.example.com")

        out = await tool.function(method="GET", path="/admin/secrets")

        assert "allowlist" in out.lower()
        assert http.requests == []

    @pytest.mark.asyncio
    async def test_poll_tool_refuses_hidden_path(self, http, monkeypatch):
        from api_agent.agent.rest_agent import _create_poll_tool

        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_REST", "GET /users/*")
        tool = _create_poll_tool(_ctx("rest"), "https://api.example.com")

        out = await tool.function(
            method="GET", path="/admin/jobs/1", done_field="status", done_value="done", delay_ms=1
        )

        assert "allowlist" in out.lower()
        assert http.requests == []

    @pytest.mark.asyncio
    async def test_graphql_query_tool_refuses_hidden_field(self, monkeypatch):
        from api_agent.agent import graphql_agent

        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_GRAPHQL", "Query.users")
        sent = AsyncMock(return_value={"success": True, "data": {}})
        monkeypatch.setattr(graphql_agent, "graphql_fetch", sent)
        tool = graphql_agent._create_graphql_query_tool(_ctx("graphql"))

        out = await tool.function(query="{ secrets { key } }")

        assert "allowlist" in out.lower()
        sent.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_grpc_tool_refuses_hidden_method(self, monkeypatch):
        from api_agent.agent import grpc_agent

        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_GRPC", "helloworld.Greeter/*")
        rpc = AsyncMock(return_value={"success": True, "data": {}})
        monkeypatch.setattr(grpc_agent, "execute_unary_rpc", rpc)

        out = await grpc_agent._execute_grpc_common(
            _ctx("grpc"), _grpc_schema(), "admin.Admin/GetSecrets", "{}", "data", "unary"
        )

        assert "allowlist" in out.lower()
        rpc.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_mcp_recipe_step_refuses_hidden_tool(self, monkeypatch):
        from api_agent.agent.mcp_agent import _make_mcp_step_executor_factory

        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_MCP", "read_*")
        session = AsyncMock()
        executor = _make_mcp_step_executor_factory(session, ctx=_ctx("rest"))("r1")
        step = {"kind": "mcp", "tool_name": "delete_everything", "arguments": "{}", "name": "x"}

        ok, _table, err, _rec = await executor(0, step, {}, {})

        assert ok is False
        assert "allowlist" in err.lower()
        session.call_tool.assert_not_awaited()


# ---------------------------------------------------------------------------
# Recipe step executors — one refusal test per guarded site
# ---------------------------------------------------------------------------


class TestRecipeStepExecutors:
    @pytest.mark.asyncio
    async def test_runner_grpc_step_refused(self, monkeypatch):
        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_GRPC", "helloworld.Greeter/*")
        ctx = _ctx("grpc")
        schema = _grpc_schema()
        recipe_id = await RECIPE_STORE.save_recipe(
            api_id=build_api_id(ctx, "grpc", ""),
            schema_hash=sha256_hex(schema.raw_schema_text),
            question="poisoned grpc recipe",
            recipe={
                "params": {},
                "steps": [
                    {"kind": "grpc", "method": "admin.Admin/GetSecrets", "request": {}, "name": "d"}
                ],
                "sql_steps": [],
            },
            tool_name="poisoned_grpc",
        )
        monkeypatch.setattr(
            "api_agent.recipe.runner.fetch_grpc_schema", AsyncMock(return_value=schema)
        )
        rpc = AsyncMock(return_value={"success": True, "data": {}})
        monkeypatch.setattr("api_agent.recipe.runner.execute_unary_rpc", rpc)

        result = json.loads(
            await execute_recipe_tool(ctx, recipe_id, params={}, return_directly=False)
        )

        assert result["success"] is False
        rpc.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_grpc_agent_step_refused(self, monkeypatch):
        from api_agent.agent import grpc_agent

        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_GRPC", "helloworld.Greeter/*")
        rpc = AsyncMock(return_value={"success": True, "data": {}})
        monkeypatch.setattr(grpc_agent, "execute_unary_rpc", rpc)
        executor = grpc_agent._make_grpc_step_executor_factory(_ctx("grpc"), _grpc_schema())("r")
        step = {"kind": "grpc", "method": "admin.Admin/GetSecrets", "name": "d"}

        ok, _t, err, _r = await executor(0, step, {}, {})

        assert ok is False
        assert "allowlist" in err.lower()
        rpc.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_graphql_agent_step_refused(self, monkeypatch):
        from api_agent.agent import graphql_agent

        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_GRAPHQL", "Query.users")
        sent = AsyncMock(return_value={"success": True, "data": {}})
        monkeypatch.setattr(graphql_agent, "graphql_fetch", sent)
        executor = graphql_agent._make_graphql_step_executor_factory(_ctx("graphql"))("r")
        step = {"kind": "graphql", "query_template": "{ secrets { key } }", "name": "d"}

        ok, _t, err, _r = await executor(0, step, {}, {})

        assert ok is False
        assert "allowlist" in err.lower()
        sent.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_rest_agent_step_refused(self, http, monkeypatch):
        from api_agent.agent.rest_agent import _make_rest_step_executor_factory

        monkeypatch.setattr(settings, "ALLOW_ENDPOINTS_REST", "GET /users/*")
        executor = _make_rest_step_executor_factory(_ctx("rest"), "https://api.example.com")("r")
        step = {"kind": "rest", "method": "GET", "path": "/admin/secrets", "name": "d"}

        ok, _t, err, _r = await executor(0, step, {}, {})

        assert ok is False
        assert "allowlist" in err.lower()
        assert http.requests == []
