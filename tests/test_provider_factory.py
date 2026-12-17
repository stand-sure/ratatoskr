"""Tests for create_schema_reduction_provider() — provider-generalization feature."""

from __future__ import annotations

import os

import pytest

from api_agent.config import Settings
from api_agent.llm.factory import create_schema_reduction_provider


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Remove all API_AGENT_*, OPENAI_*, and ANTHROPIC_* env vars."""
    for key in list(os.environ):
        if key.startswith(("API_AGENT_", "OPENAI_", "ANTHROPIC_")):
            monkeypatch.delenv(key, raising=False)


class TestFactoryProviderResolution:
    """Factory returns the correct provider type based on settings."""

    def test_returns_anthropic_when_provider_is_anthropic(self, monkeypatch):
        monkeypatch.setenv("API_AGENT_PROVIDER", "anthropic")
        monkeypatch.setenv("API_AGENT_API_KEY", "sk-test")
        s = Settings()
        p = create_schema_reduction_provider(s)
        assert p is not None
        assert p.provider_name == "anthropic"

    def test_returns_openai_when_provider_is_openai(self, monkeypatch):
        monkeypatch.setenv("API_AGENT_PROVIDER", "openai")
        monkeypatch.setenv("API_AGENT_API_KEY", "sk-test")
        s = Settings()
        p = create_schema_reduction_provider(s)
        assert p is not None
        assert p.provider_name == "openai"

    def test_returns_compat_when_provider_is_openai_compat(self, monkeypatch):
        monkeypatch.setenv("API_AGENT_PROVIDER", "openai-compat")
        monkeypatch.setenv("API_AGENT_BASE_URL", "http://localhost:11434/v1")
        s = Settings()
        p = create_schema_reduction_provider(s)
        assert p is not None
        assert p.provider_name == "openai-compat"

    def test_inherits_main_provider_when_override_empty(self, monkeypatch):
        """AC-5: SCHEMA_REDUCTION_PROVIDER defaults to main PROVIDER."""
        monkeypatch.setenv("API_AGENT_PROVIDER", "anthropic")
        monkeypatch.setenv("API_AGENT_API_KEY", "sk-test")
        s = Settings()
        assert s.SCHEMA_REDUCTION_PROVIDER == ""
        p = create_schema_reduction_provider(s)
        assert p is not None
        assert p.provider_name == "anthropic"

    def test_override_provider_used(self, monkeypatch):
        """When SCHEMA_REDUCTION_PROVIDER is set, it takes precedence."""
        monkeypatch.setenv("API_AGENT_PROVIDER", "openai")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
        monkeypatch.setenv("API_AGENT_SCHEMA_REDUCTION_PROVIDER", "anthropic")
        s = Settings()
        p = create_schema_reduction_provider(s)
        assert p is not None
        assert p.provider_name == "anthropic"


class TestFactoryApiKeyResolution:
    """Factory inherits main API_KEY when no override is set."""

    def test_inherits_main_api_key(self, monkeypatch):
        """AC-6: SCHEMA_REDUCTION_API_KEY defaults to main API_KEY."""
        monkeypatch.setenv("API_AGENT_PROVIDER", "anthropic")
        monkeypatch.setenv("API_AGENT_API_KEY", "sk-main")
        s = Settings()
        p = create_schema_reduction_provider(s)
        assert p is not None
        assert p.api_key == "sk-main"

    def test_override_api_key_used(self, monkeypatch):
        monkeypatch.setenv("API_AGENT_PROVIDER", "anthropic")
        monkeypatch.setenv("API_AGENT_API_KEY", "sk-main")
        monkeypatch.setenv("API_AGENT_SCHEMA_REDUCTION_API_KEY", "sk-reduction")
        s = Settings()
        p = create_schema_reduction_provider(s)
        assert p is not None
        assert p.api_key == "sk-reduction"

    def test_returns_none_for_cloud_provider_without_key(self):
        """Cloud providers (openai, anthropic) require an API key."""
        s = Settings()
        p = create_schema_reduction_provider(s)
        assert p is None

    def test_returns_provider_for_compat_without_key(self, monkeypatch):
        """openai-compat (Ollama) doesn't need an API key."""
        monkeypatch.setenv("API_AGENT_PROVIDER", "openai-compat")
        monkeypatch.setenv("API_AGENT_BASE_URL", "http://localhost:11434/v1")
        s = Settings()
        p = create_schema_reduction_provider(s)
        assert p is not None


class TestFactoryBaseUrl:
    """Factory resolves base_url correctly."""

    def test_uses_reduction_base_url_when_set(self, monkeypatch):
        monkeypatch.setenv("API_AGENT_PROVIDER", "openai-compat")
        monkeypatch.setenv("API_AGENT_BASE_URL", "http://main:11434/v1")
        monkeypatch.setenv("API_AGENT_SCHEMA_REDUCTION_BASE_URL", "http://reduction:11434/v1")
        s = Settings()
        p = create_schema_reduction_provider(s)
        assert p is not None
        assert p.base_url == "http://reduction:11434/v1"

    def test_falls_back_to_main_base_url(self, monkeypatch):
        monkeypatch.setenv("API_AGENT_PROVIDER", "openai-compat")
        monkeypatch.setenv("API_AGENT_BASE_URL", "http://main:11434/v1")
        s = Settings()
        p = create_schema_reduction_provider(s)
        assert p is not None
        assert p.base_url == "http://main:11434/v1"


class TestFactoryModel:
    """Factory uses the right model."""

    def test_uses_reduction_model_when_set(self, monkeypatch):
        monkeypatch.setenv("API_AGENT_PROVIDER", "anthropic")
        monkeypatch.setenv("API_AGENT_API_KEY", "sk-test")
        monkeypatch.setenv("API_AGENT_SCHEMA_REDUCTION_MODEL", "claude-haiku-4-5-20251001")
        s = Settings()
        p = create_schema_reduction_provider(s)
        assert p is not None
        assert p.model == "claude-haiku-4-5-20251001"

    def test_default_model_per_provider(self, monkeypatch):
        """Empty model uses provider-specific default."""
        monkeypatch.setenv("API_AGENT_PROVIDER", "anthropic")
        monkeypatch.setenv("API_AGENT_API_KEY", "sk-test")
        s = Settings()
        p = create_schema_reduction_provider(s)
        assert p is not None
        assert p.model == "claude-haiku-4-5-20251001"  # Anthropic default for reduction


class TestFactoryTimeout:
    """AC-13 (S-1): Factory bakes timeout into provider HTTP client."""

    def test_timeout_injected(self, monkeypatch):
        monkeypatch.setenv("API_AGENT_PROVIDER", "anthropic")
        monkeypatch.setenv("API_AGENT_API_KEY", "sk-test")
        monkeypatch.setenv("API_AGENT_SCHEMA_REDUCTION_TIMEOUT_MS", "5000")
        s = Settings()
        p = create_schema_reduction_provider(s)
        assert p is not None
        # AnthropicProvider stores client as an attribute; SDK timeout is a float
        from api_agent.llm.anthropic_provider import AnthropicProvider

        assert isinstance(p, AnthropicProvider)
        assert p.client.timeout == 5.0


class TestFactoryCompatRequiresBaseUrl:
    """Schema reduction is optional: without a usable endpoint it is skipped."""

    def test_skipped_when_compat_has_no_base_url(self, monkeypatch):
        """Raising here failed every query; a main openai-compat provider still raises."""
        monkeypatch.setenv("API_AGENT_PROVIDER", "openai-compat")
        # No BASE_URL set
        s = Settings()
        assert create_schema_reduction_provider(s) is None


class TestFactoryUnknownProvider:
    """Unknown provider type returns None."""

    def test_returns_none_for_unknown_provider(self, monkeypatch):
        monkeypatch.setenv("API_AGENT_SCHEMA_REDUCTION_PROVIDER", "llama-direct")
        monkeypatch.setenv("API_AGENT_API_KEY", "sk-test")
        s = Settings()
        p = create_schema_reduction_provider(s)
        assert p is None


def _key(provider: object) -> str:
    return getattr(provider, "client").api_key


class TestKeyMatchesProvider:
    """With several LLM keys exported, each provider must get its own."""

    @pytest.fixture(autouse=True)
    def _both_keys(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)  # no stray .env
        monkeypatch.setenv("OPENAI_API_KEY", "sk-openai")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant")

    @pytest.mark.parametrize(
        ("provider", "expected"), [("anthropic", "sk-ant"), ("openai", "sk-openai")]
    )
    def test_reduction_and_main_use_the_providers_own_key(self, monkeypatch, provider, expected):
        import api_agent.agent.model as model

        monkeypatch.setenv("API_AGENT_PROVIDER", provider)
        monkeypatch.setattr(model, "_provider", None)
        reduction = create_schema_reduction_provider(Settings())
        assert _key(reduction) == expected
        assert _key(model.get_provider()) == expected

    def test_reduction_provider_may_differ_from_main(self, monkeypatch):
        monkeypatch.setenv("API_AGENT_PROVIDER", "openai")
        monkeypatch.setenv("API_AGENT_SCHEMA_REDUCTION_PROVIDER", "anthropic")
        p = create_schema_reduction_provider(Settings())
        assert _key(p) == "sk-ant"

    def test_explicit_key_still_wins(self, monkeypatch):
        monkeypatch.setenv("API_AGENT_PROVIDER", "anthropic")
        monkeypatch.setenv("API_AGENT_API_KEY", "sk-explicit")
        p = create_schema_reduction_provider(Settings())
        assert _key(p) == "sk-explicit"

    def test_keys_in_dotenv_resolve_the_same_way(self, monkeypatch, tmp_path):
        monkeypatch.delenv("OPENAI_API_KEY")
        monkeypatch.delenv("ANTHROPIC_API_KEY")
        (tmp_path / ".env").write_text("OPENAI_API_KEY=sk-openai\nANTHROPIC_API_KEY=sk-ant\n")
        monkeypatch.setenv("API_AGENT_PROVIDER", "anthropic")
        assert _key(create_schema_reduction_provider(Settings())) == "sk-ant"

    def test_anthropic_key_never_goes_to_openai(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY")
        monkeypatch.setenv("API_AGENT_PROVIDER", "openai")
        assert create_schema_reduction_provider(Settings()) is None
        monkeypatch.setenv("API_AGENT_PROVIDER", "openai-compat")
        monkeypatch.setenv("API_AGENT_BASE_URL", "http://vllm:8000/v1")
        assert _key(create_schema_reduction_provider(Settings())) == "not-needed"

    def test_openai_key_never_goes_to_anthropic(self, monkeypatch):
        monkeypatch.delenv("ANTHROPIC_API_KEY")
        monkeypatch.setenv("API_AGENT_PROVIDER", "anthropic")
        assert create_schema_reduction_provider(Settings()) is None

    def test_anthropic_ignores_openai_base_url(self, monkeypatch):
        import api_agent.agent.model as model

        monkeypatch.setenv("OPENAI_BASE_URL", "https://openai-proxy.example/v1")
        monkeypatch.setenv("API_AGENT_PROVIDER", "anthropic")
        monkeypatch.setattr(model, "_provider", None)
        for p in (create_schema_reduction_provider(Settings()), model.get_provider()):
            assert "openai-proxy" not in str(getattr(p, "client").base_url)
        monkeypatch.setenv("API_AGENT_PROVIDER", "openai")
        p = create_schema_reduction_provider(Settings())
        assert "openai-proxy" in str(getattr(p, "client").base_url)

    @pytest.mark.parametrize(
        ("env", "key", "url"),
        [
            # The main key alone belongs to the main provider: use OpenAI's own pair.
            (
                {"PROVIDER": "anthropic", "API_KEY": "sk-main", "REDUCE": "openai"},
                "sk-openai",
                "https://api.openai.com/v1",
            ),
            # A key and URL set together are a gateway, inherited together.
            (
                {"PROVIDER": "anthropic", "API_KEY": "gw", "BASE_URL": "http://gw:4000/"}
                | {"REDUCE": "openai-compat"},
                "gw",
                "http://gw:4000/",
            ),
            # A keyless local main server does not attract the OpenAI key.
            (
                {"PROVIDER": "openai-compat", "BASE_URL": "http://gpu:8000/v1/"}
                | {"REDUCE": "openai"},
                "sk-openai",
                "https://api.openai.com/v1",
            ),
            # Only a URL: usable for openai-compat, which needs one.
            (
                {"PROVIDER": "anthropic", "BASE_URL": "http://gw:4000/", "REDUCE": "openai-compat"},
                "not-needed",
                "http://gw:4000/",
            ),
        ],
    )
    def test_reduction_key_stays_with_its_endpoint(self, monkeypatch, env, key, url):
        for name, value in env.items():
            name = name.replace("REDUCE", "SCHEMA_REDUCTION_PROVIDER")
            monkeypatch.setenv(f"API_AGENT_{name}", value)
        p = create_schema_reduction_provider(Settings())
        assert (_key(p), str(getattr(p, "client").base_url).rstrip("/")) == (key, url.rstrip("/"))

    def test_reduction_key_not_sent_to_the_main_server(self, monkeypatch):
        monkeypatch.setenv("API_AGENT_PROVIDER", "openai-compat")
        monkeypatch.setenv("API_AGENT_API_KEY", "dummy")
        monkeypatch.setenv("API_AGENT_BASE_URL", "http://gpu:8000/v1")
        monkeypatch.setenv("API_AGENT_SCHEMA_REDUCTION_PROVIDER", "anthropic")
        monkeypatch.setenv("API_AGENT_SCHEMA_REDUCTION_API_KEY", "sk-reduction")
        # It may be a gateway key or a vendor key: guessing would leak it one way or the other.
        assert create_schema_reduction_provider(Settings()) is None
        monkeypatch.setenv("API_AGENT_SCHEMA_REDUCTION_BASE_URL", "https://api.anthropic.com")
        assert _key(create_schema_reduction_provider(Settings())) == "sk-reduction"

    def test_reduction_key_without_a_url_warns(self, monkeypatch):
        """openai-compat has no default endpoint, so it is skipped, not sent to the main one."""
        from unittest.mock import patch

        from api_agent.llm import factory

        monkeypatch.setenv("API_AGENT_PROVIDER", "anthropic")
        monkeypatch.setenv("API_AGENT_BASE_URL", "http://gw:4000")
        monkeypatch.setenv("API_AGENT_SCHEMA_REDUCTION_PROVIDER", "openai-compat")
        monkeypatch.setenv("API_AGENT_SCHEMA_REDUCTION_API_KEY", "sk-other")
        with patch.object(factory, "logger") as log:
            assert create_schema_reduction_provider(Settings()) is None
        assert "API_AGENT_SCHEMA_REDUCTION_BASE_URL" in str(log.warning.call_args_list)
        assert "sk-other" not in str(log.mock_calls)

    def test_main_key_not_sent_to_another_providers_server(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY")
        monkeypatch.setenv("API_AGENT_PROVIDER", "anthropic")
        monkeypatch.setenv("API_AGENT_API_KEY", "sk-main")
        monkeypatch.setenv("API_AGENT_SCHEMA_REDUCTION_PROVIDER", "openai")
        assert create_schema_reduction_provider(Settings()) is None
        monkeypatch.setenv("API_AGENT_SCHEMA_REDUCTION_PROVIDER", "openai-compat")
        monkeypatch.setenv("API_AGENT_SCHEMA_REDUCTION_BASE_URL", "http://gpu:8000/v1")
        assert _key(create_schema_reduction_provider(Settings())) == "not-needed"
        monkeypatch.setenv("API_AGENT_BASE_URL", "http://gw:4000")
        assert _key(create_schema_reduction_provider(Settings())) == "not-needed"
