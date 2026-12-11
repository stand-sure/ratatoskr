"""``${NAME}`` placeholders in headers, filled from API_AGENT_HDR_* env vars.

Ported from upstream agoda-com/api-agent PR #10 with two restrictions: it is off
unless HEADER_ENV_INTERPOLATION=true, and only variables prefixed
``API_AGENT_HDR_`` can be read. Without the prefix, any MCP client could put
``${API_AGENT_API_KEY}`` in a header aimed at its own host and receive the
server's secrets.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from api_agent.config import settings
from api_agent.context import MissingHeaderError, get_request_context


@pytest.fixture
def enabled(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.setattr(settings, "HEADER_ENV_INTERPOLATION", True)
    monkeypatch.setenv("API_AGENT_HDR_TOKEN", "s3cret")
    monkeypatch.setenv("API_AGENT_HDR_HOST", "api.example.com")
    monkeypatch.setenv("API_AGENT_API_KEY", "server-llm-key")
    return monkeypatch


def _ctx(**headers: str):
    base = {"x-target-url": "https://api.example.com/graphql", "x-api-type": "graphql"}
    base.update(headers)
    with patch("api_agent.context.get_http_headers", return_value=base):
        return get_request_context()


def test_disabled_by_default_leaves_placeholders(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_AGENT_HDR_TOKEN", "s3cret")
    assert settings.HEADER_ENV_INTERPOLATION is False
    ctx = _ctx(**{"x-target-headers": '{"Authorization": "Bearer ${TOKEN}"}'})
    assert ctx.target_headers == {"Authorization": "Bearer ${TOKEN}"}


def test_expands_target_header_values(enabled) -> None:
    ctx = _ctx(**{"x-target-headers": '{"Authorization": "Bearer ${TOKEN}", "N": 3}'})
    assert ctx.target_headers == {"Authorization": "Bearer s3cret", "N": 3}


def test_expands_target_and_base_url(enabled) -> None:
    ctx = _ctx(
        **{
            "x-target-url": "https://${HOST}/graphql",
            "x-base-url": "https://${HOST}/v1",
        }
    )
    assert ctx.target_url == "https://api.example.com/graphql"
    assert ctx.base_url == "https://api.example.com/v1"


def test_unprefixed_server_secrets_unreachable(enabled) -> None:
    ctx = _ctx(
        **{
            "x-target-url": "https://api.example.com/graphql?k=${API_AGENT_API_KEY}",
            "x-target-headers": '{"X": "${API_AGENT_API_KEY}", "Y": "${API_KEY}"}',
        }
    )
    assert "server-llm-key" not in ctx.target_url
    assert ctx.target_headers == {"X": "${API_AGENT_API_KEY}", "Y": "${API_KEY}"}


def test_unknown_variable_left_literal(enabled) -> None:
    ctx = _ctx(**{"x-target-headers": '{"A": "${NOPE}"}'})
    assert ctx.target_headers == {"A": "${NOPE}"}


def test_value_with_quotes_cannot_inject_json(enabled) -> None:
    enabled.setenv("API_AGENT_HDR_TOKEN", 'x", "Injected": "y')
    ctx = _ctx(**{"x-target-headers": '{"Authorization": "${TOKEN}"}'})
    assert ctx.target_headers == {"Authorization": 'x", "Injected": "y'}


def test_expanded_url_still_ssrf_checked(enabled) -> None:
    enabled.setenv("API_AGENT_HDR_HOST", "127.0.0.1")
    with pytest.raises(MissingHeaderError, match="Private/internal"):
        _ctx(**{"x-target-url": "https://${HOST}/graphql"})


def test_other_headers_not_expanded(enabled) -> None:
    ctx = _ctx(**{"x-poll-paths": '["/${TOKEN}"]'})
    assert ctx.poll_paths == ("/${TOKEN}",)
