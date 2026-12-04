"""LLM provider selection. Business logic never imports a concrete provider; it asks `get_provider()`."""

from __future__ import annotations

from app.copilot.providers.base import LLMProvider, ProviderError
from app.core.config import Settings, get_settings

_override: LLMProvider | None = None


def get_provider(settings: Settings | None = None) -> LLMProvider:
    if _override is not None:
        return _override
    settings = settings or get_settings()
    if settings.llm_provider == "anthropic":
        from app.copilot.providers.anthropic_provider import AnthropicProvider

        return AnthropicProvider(settings)
    from app.copilot.providers.rule_based import RuleBasedProvider

    return RuleBasedProvider()


def set_provider_override(provider: LLMProvider | None) -> None:
    """Tests (and evaluation scripts) inject a scripted provider through the same interface."""
    global _override
    _override = provider


__all__ = ["LLMProvider", "ProviderError", "get_provider", "set_provider_override"]
