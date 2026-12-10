"""Wire-level tests for the OpenAI providers through the real openai SDK.

The other provider tests stub ``chat.completions.create`` directly, so they
cannot detect changes in the SDK's HTTP layer, request serialization, response
parsing or error mapping. openai>=3 moved to HTTPX2; these tests drive a real
``AsyncOpenAI`` client over an ``httpx2.MockTransport`` so that boundary is
exercised end to end.
"""

from __future__ import annotations

import json
from typing import Any

import httpx2
import openai
import pytest
from openai import AsyncOpenAI

from api_agent.llm.openai_compat import OpenAICompatProvider
from api_agent.llm.openai_provider import OpenAIProvider

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "graphql_query",
            "description": "Run a query",
            "parameters": {"type": "object", "properties": {"q": {"type": "string"}}},
        },
    }
]


def _completion_json(
    content: str | None = None, tool_calls: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 1,
        "model": "test-model",
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": "tool_calls" if tool_calls else "stop",
            }
        ],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
    }


class _Recorder:
    """httpx2 MockTransport handler that records request bodies and replays responses."""

    def __init__(self, responses: list[httpx2.Response]):
        self._responses = list(responses)
        self.bodies: list[dict[str, Any]] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        assert request.url.path.endswith("/chat/completions")
        self.bodies.append(json.loads(request.content))
        return self._responses.pop(0)


def _client(base_url: str, recorder: _Recorder) -> AsyncOpenAI:
    return AsyncOpenAI(
        api_key="test-key",
        base_url=base_url,
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(recorder)),
    )


def _error(status: int, message: str) -> httpx2.Response:
    return httpx2.Response(
        status, json={"error": {"message": message, "type": "invalid_request_error"}}
    )


class TestOpenAIProviderWire:
    @pytest.mark.asyncio
    async def test_parses_tool_calls_and_usage(self):
        recorder = _Recorder(
            [
                httpx2.Response(
                    200,
                    json=_completion_json(
                        tool_calls=[
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "graphql_query",
                                    "arguments": '{"q": "{ users { id } }"}',
                                },
                            }
                        ]
                    ),
                )
            ]
        )
        provider = OpenAIProvider(model="gpt-test", api_key="test-key")
        provider.client = _client("https://api.openai.com/v1", recorder)

        result = await provider.complete(
            [{"role": "user", "content": "hi"}], tools=TOOLS, max_tokens=123
        )

        assert len(result.tool_calls) == 1
        assert result.tool_calls[0].id == "call_1"
        assert result.tool_calls[0].name == "graphql_query"
        assert result.tool_calls[0].arguments == {"q": "{ users { id } }"}
        assert result.usage == {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}

        body = recorder.bodies[0]
        assert body["model"] == "gpt-test"
        assert body["max_tokens"] == 123
        assert body["temperature"] == 0.0
        assert body["tools"] == TOOLS

    @pytest.mark.asyncio
    async def test_text_response(self):
        recorder = _Recorder([httpx2.Response(200, json=_completion_json(content="hello"))])
        provider = OpenAIProvider(model="gpt-test", api_key="test-key")
        provider.client = _client("https://api.openai.com/v1", recorder)

        result = await provider.complete([{"role": "user", "content": "hi"}])

        assert result.content == "hello"
        assert result.tool_calls == []
        assert "tools" not in recorder.bodies[0]

    def test_timeout_reaches_sdk_client(self):
        provider = OpenAIProvider(model="gpt-test", api_key="test-key", timeout=5.0)
        assert provider.client.timeout == 5.0


class TestOpenAICompatProviderWire:
    BASE_URL = "http://localhost:11434/v1"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("status", "error_cls"),
        [(400, openai.BadRequestError), (422, openai.UnprocessableEntityError)],
    )
    async def test_tool_unsupported_error_retries_without_tools(self, status, error_cls):
        recorder = _Recorder(
            [
                _error(status, "this model does not support tools"),
                httpx2.Response(200, json=_completion_json(content="fallback")),
            ]
        )
        provider = OpenAICompatProvider(model="llama3", base_url=self.BASE_URL)
        provider.client = _client(self.BASE_URL, recorder)

        result = await provider.complete([{"role": "user", "content": "hi"}], tools=TOOLS)

        assert result.content == "fallback"
        assert len(recorder.bodies) == 2
        assert recorder.bodies[0]["tools"] == TOOLS
        assert "tools" not in recorder.bodies[1]
        assert recorder.bodies[1]["max_tokens"] == 4096

    @pytest.mark.asyncio
    async def test_non_tool_bad_request_propagates(self):
        recorder = _Recorder([_error(400, "max_tokens exceeds context window")])
        provider = OpenAICompatProvider(model="llama3", base_url=self.BASE_URL)
        provider.client = _client(self.BASE_URL, recorder)

        with pytest.raises(openai.BadRequestError) as exc_info:
            await provider.complete([{"role": "user", "content": "hi"}], tools=TOOLS)

        assert exc_info.value.status_code == 400
        assert len(recorder.bodies) == 1

    def test_timeout_reaches_sdk_client(self):
        provider = OpenAICompatProvider(model="llama3", base_url=self.BASE_URL, timeout=7.5)
        assert provider.client.timeout == 7.5
