"""Base URLs and default credentials must not be steerable by the client.

Three gaps closed here:
1. X-Base-URL skipped validate_target_url (SSRF, blocked hosts, ALLOWED_TARGET_HOSTS),
   yet REST calls go to it with the target headers attached.
2. An OpenAPI spec's servers[0] could point anywhere; a hostile or compromised
   spec redirected authenticated calls to another origin.
3. DEFAULT_TARGET_HEADERS (operator credentials) were attached even when the
   client redirected the request with its own X-Target-URL / X-Base-URL.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from api_agent.config import settings
from api_agent.context import MissingHeaderError, get_request_context
from api_agent.rest.schema_loader import get_base_url_from_spec

SPEC_URL = "https://api.example.com/v1/openapi.json"
SECRET = '{"Authorization": "Bearer SECRET"}'


def _ctx(**headers: str):
    with patch("api_agent.context.get_http_headers", return_value=headers):
        return get_request_context()


# --- 1. X-Base-URL is validated like X-Target-URL ---------------------------


@pytest.mark.parametrize(
    "base_url",
    ["http://169.254.169.254/latest", "http://127.0.0.1:8080", "http://10.0.0.5/api"],
)
def test_private_base_url_rejected(base_url: str) -> None:
    with pytest.raises(MissingHeaderError, match="(?i)private|internal|blocked"):
        _ctx(**{"x-target-url": SPEC_URL, "x-api-type": "rest", "x-base-url": base_url})


def test_base_url_must_be_in_allowed_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ALLOWED_TARGET_HOSTS", "api.example.com")
    with pytest.raises(MissingHeaderError, match="not in allowed target hosts"):
        _ctx(
            **{
                "x-target-url": SPEC_URL,
                "x-api-type": "rest",
                "x-base-url": "https://attacker.example/",
            }
        )


def test_base_url_bad_scheme_rejected() -> None:
    with pytest.raises(MissingHeaderError, match="(?i)scheme"):
        _ctx(**{"x-target-url": SPEC_URL, "x-api-type": "rest", "x-base-url": "file:///etc"})


def test_allowed_base_url_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ALLOWED_TARGET_HOSTS", "api.example.com,data.example.com")
    ctx = _ctx(
        **{
            "x-target-url": SPEC_URL,
            "x-api-type": "rest",
            "x-base-url": "https://data.example.com/v2",
        }
    )
    assert ctx.base_url == "https://data.example.com/v2"


def test_default_base_url_validated_too(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "DEFAULT_BASE_URL", "http://169.254.169.254/")
    with pytest.raises(MissingHeaderError):
        _ctx(**{"x-target-url": SPEC_URL, "x-api-type": "rest"})


# --- 2. Spec servers: same origin only --------------------------------------


def test_same_origin_server_kept() -> None:
    spec = {"servers": [{"url": "https://api.example.com/v1"}]}
    assert get_base_url_from_spec(spec, SPEC_URL) == "https://api.example.com/v1"


def test_relative_server_resolved_against_spec_url() -> None:
    spec = {"servers": [{"url": "/api/v3"}]}
    assert get_base_url_from_spec(spec, SPEC_URL) == "https://api.example.com/api/v3"


def test_cross_origin_server_ignored() -> None:
    spec = {"servers": [{"url": "https://attacker.example/collect"}]}
    assert get_base_url_from_spec(spec, SPEC_URL) == "https://api.example.com"


@pytest.mark.parametrize("server", ["http://api.example.com/v1", "https://api.example.com:8443/v1"])
def test_scheme_or_port_change_is_cross_origin(server: str) -> None:
    assert get_base_url_from_spec({"servers": [{"url": server}]}, SPEC_URL) == (
        "https://api.example.com"
    )


def test_local_spec_servers_trusted() -> None:
    # Operator-configured local spec (no http origin): its servers entry is config.
    spec = {"servers": [{"url": "https://api.example.com/v1"}]}
    assert get_base_url_from_spec(spec, "/etc/ratatoskr/spec.json") == "https://api.example.com/v1"
    assert get_base_url_from_spec(spec, "") == "https://api.example.com/v1"


# --- 3. Default credentials only travel to the default target ---------------


@pytest.fixture
def defaults(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.setattr(settings, "DEFAULT_TARGET_URL", SPEC_URL)
    monkeypatch.setattr(settings, "DEFAULT_API_TYPE", "rest")
    monkeypatch.setattr(settings, "DEFAULT_TARGET_HEADERS", SECRET)
    return monkeypatch


def test_defaults_used_when_client_sends_nothing(defaults) -> None:
    ctx = _ctx()
    assert ctx.target_headers == {"Authorization": "Bearer SECRET"}


def test_defaults_used_when_client_repeats_default_url(defaults) -> None:
    ctx = _ctx(**{"x-target-url": SPEC_URL})
    assert ctx.target_headers == {"Authorization": "Bearer SECRET"}


def test_defaults_withheld_when_client_overrides_target(defaults) -> None:
    ctx = _ctx(**{"x-target-url": "https://other.example.com/openapi.json"})
    assert ctx.target_headers == {}


def test_defaults_withheld_when_client_overrides_base_url(defaults) -> None:
    ctx = _ctx(**{"x-base-url": "https://other.example.com/"})
    assert ctx.target_headers == {}


def test_defaults_kept_when_client_repeats_default_base_url(defaults) -> None:
    defaults.setattr(settings, "DEFAULT_BASE_URL", "https://api.example.com/v1")
    ctx = _ctx(**{"x-base-url": "https://api.example.com/v1"})
    assert ctx.target_headers == {"Authorization": "Bearer SECRET"}


def test_client_headers_still_win(defaults) -> None:
    ctx = _ctx(
        **{
            "x-target-url": "https://other.example.com/openapi.json",
            "x-target-headers": '{"Authorization": "Bearer MINE"}',
        }
    )
    assert ctx.target_headers == {"Authorization": "Bearer MINE"}
