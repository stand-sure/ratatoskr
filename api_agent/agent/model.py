"""Shared LLM provider configuration for API agents.

Provider creation is lazy so that CLI overrides (which set env vars
before import but after the settings singleton) take effect.
"""

from __future__ import annotations

from typing import cast

from ..llm.provider import LLMProvider
from .progress import get_turn_context, increment_turn

_provider: LLMProvider | None = None


def get_provider() -> LLMProvider:
    """Get or create the shared LLM provider (lazy singleton).

    Defers creation until first use so that CLI argument overrides
    (env vars set in __main__.apply_cli_overrides) are picked up.
    """
    global _provider
    if _provider is None:
        from ..config import Settings
        from ..llm import create_provider
        from ..llm.factory import resolve_api_key
        from ..tracing import init_tracing

        # Reload settings to pick up any env var overrides from CLI
        s = Settings()
        init_tracing()

        base_url = s.BASE_URL or s.OPENAI_BASE_URL or None

        _provider = create_provider(
            provider=s.PROVIDER,
            model=s.MODEL_NAME or None,
            api_key=resolve_api_key(s, s.PROVIDER),
            base_url=base_url,
        )
    return _provider


# Backward-compatible module-level access — lazy proxy
class _ProviderProxy:
    """Proxy that defers provider creation to first attribute access."""

    def __getattr__(self, name: str):
        return getattr(get_provider(), name)


# The proxy is structurally an LLMProvider via __getattr__ delegation; cast so
# callers see the real interface instead of an opaque proxy type.
provider: LLMProvider = cast(LLMProvider, _ProviderProxy())


def get_inject_instructions():
    """Return a callback that injects turn count into instructions before each LLM call."""

    def inject(instructions: str, turn: int) -> str:
        from ..config import settings

        increment_turn()
        turn_info = get_turn_context(settings.MAX_AGENT_TURNS)
        return f"{instructions}\n\n{turn_info}"

    return inject
