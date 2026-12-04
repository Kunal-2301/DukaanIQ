"""LLM provider selection. Business logic never imports a concrete provider; it asks `get_provider()`.

`LLM_PROVIDER=none` gives the deterministic rule-based assistant. Any other value is a LangChain provider id
(anthropic, openai, google_genai, ...), so switching between Claude, OpenAI and Gemini is a configuration change.
"""

from __future__ import annotations

from typing import Any

import structlog

from app.copilot.providers.base import LLMProvider, ProviderError, ToolOutcome, ToolSpec, Turn, Usage
from app.core.config import Settings, get_settings

log = structlog.get_logger()

_override: LLMProvider | None = None
_cache: dict[str, LLMProvider] = {}  # one chat model (and HTTP connection pool) per configuration
_KEY_FIELDS = {
    "llm_provider",
    "llm_model",
    "llm_api_key",
    "llm_base_url",
    "llm_max_tokens",
    "llm_timeout_seconds",
    "llm_max_retries",
    "llm_options",
    "anthropic_effort",
    "anthropic_fallbacks",
}


class UnavailableProvider:
    """An AI provider is configured but could not be built (missing model id, integration not installed...).
    Every call fails with that configuration error, which the copilot shows as a safe message instead of a 500."""

    is_ai = True

    def __init__(self, name: str, error: ProviderError):
        self.name, self.model, self.error = name, "", error

    def start(self, history: list[tuple[str, str]], user_text: str) -> list[Any]:
        return []

    def respond(self, system: str, messages: list[Any], tools: list[ToolSpec]) -> Turn:
        raise self.error

    def append_turn(self, messages: list[Any], turn: Turn, outcomes: list[ToolOutcome]) -> None:
        return None

    def extract_json(self, system: str, content_blocks: list[dict], schema: dict) -> tuple[dict, Usage, str]:
        raise self.error


def _build(settings: Settings) -> LLMProvider:
    if settings.llm_provider in ("", "none"):
        from app.copilot.providers.rule_based import RuleBasedProvider

        return RuleBasedProvider()
    from app.copilot.providers.langchain_provider import LangChainProvider

    try:
        return LangChainProvider(settings)
    except ProviderError as e:
        log.error("llm.provider_unavailable", provider=settings.llm_provider, error=str(e))
        return UnavailableProvider(settings.llm_provider, e)


def get_provider(settings: Settings | None = None) -> LLMProvider:
    if _override is not None:
        return _override
    settings = settings or get_settings()
    from app.copilot.providers.langchain_provider import credential_fingerprint

    key = settings.model_dump_json(include=_KEY_FIELDS) + credential_fingerprint(settings.llm_provider)
    if key not in _cache:
        _cache[key] = _build(settings)
    return _cache[key]


def set_provider_override(provider: LLMProvider | None) -> None:
    """Tests (and evaluation scripts) inject a scripted provider through the same interface."""
    global _override
    _override = provider


__all__ = ["LLMProvider", "ProviderError", "UnavailableProvider", "get_provider", "set_provider_override"]
