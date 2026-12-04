"""Claude via the official Anthropic Python SDK (messages API, manual tool loop driven by the copilot service).

Defaults: model `claude-opus-5-5` (thinking is always on for this model; depth is controlled with
`output_config.effort`), automatic prompt caching (frozen system prompt + deterministic tool list), strict tool
schemas, `tool_choice` auto, and server-side refusal fallback (`fallbacks="default"`, beta
`server-side-fallback-2026-07-01`) which can be switched off with ANTHROPIC_FALLBACKS=false.
"""

from __future__ import annotations

import json
from typing import Any

from app.copilot.providers.base import ProviderError, ToolCall, ToolOutcome, ToolSpec, Turn, Usage
from app.core.config import Settings

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider:
    name = "anthropic"
    is_ai = True

    def __init__(self, settings: Settings):
        try:
            import anthropic
        except ImportError as e:  # pragma: no cover - optional dependency group "ai"
            raise ProviderError("Anthropic SDK not installed (pip install 'dukaaniq-api[ai]')") from e
        self._anthropic = anthropic
        # No key in settings -> the SDK resolves ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN / `ant auth login` profile.
        self.client = anthropic.Anthropic(api_key=settings.anthropic_api_key or None, max_retries=2, timeout=120.0)
        self.model = settings.anthropic_model or "claude-opus-5-5"
        self.effort = settings.anthropic_effort
        self.fallbacks = settings.anthropic_fallbacks

    # ------------------------------------------------------------------ chat
    def start(self, history: list[tuple[str, str]], user_text: str) -> list[Any]:
        msgs: list[Any] = [{"role": r, "content": t} for r, t in history if r in ("user", "assistant") and t]
        msgs.append({"role": "user", "content": user_text})
        return msgs

    def _create(self, **kw: Any) -> Any:
        a = self._anthropic
        common = {
            "model": self.model,
            "max_tokens": 16000,
            "output_config": {"effort": self.effort, **kw.pop("output_config_extra", {})},
            "cache_control": {"type": "ephemeral"},
            **kw,
        }
        try:
            if self.fallbacks:
                return self.client.beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **common)
            return self.client.messages.create(**common)
        except a.AuthenticationError as e:
            raise ProviderError("AI provider rejected the credentials. Check the Anthropic API key.", kind="auth") from e
        except a.PermissionDeniedError as e:
            raise ProviderError("AI provider denied access for this key.", kind="auth") from e
        except a.NotFoundError as e:
            raise ProviderError(f"AI model '{self.model}' not found.", kind="config") from e
        except a.RateLimitError as e:
            raise ProviderError(
                "AI provider is rate limiting requests. Try again shortly.", retryable=True, kind="rate_limit"
            ) from e
        except a.BadRequestError as e:
            raise ProviderError(f"AI request was rejected: {e.message}", kind="bad_request") from e
        except a.APIStatusError as e:
            raise ProviderError(
                f"AI provider error ({e.status_code}). Try again later.", retryable=e.status_code >= 500, kind="server"
            ) from e
        except a.APIConnectionError as e:
            raise ProviderError("Cannot reach the AI provider (network).", retryable=True, kind="network") from e

    @staticmethod
    def _usage(resp: Any) -> Usage:
        u = resp.usage
        return Usage(
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
        )

    def respond(self, system: str, messages: list[Any], tools: list[ToolSpec]) -> Turn:
        tool_defs = [
            {"name": t.name, "description": t.description, "input_schema": t.input_schema, "strict": True} for t in tools
        ]
        resp = self._create(system=system, messages=messages, tools=tool_defs)
        calls: list[ToolCall] = []
        texts: list[str] = []
        for block in resp.content:
            if block.type == "text":
                texts.append(block.text)
            elif block.type == "tool_use":
                inp = block.input if isinstance(block.input, dict) else json.loads(block.input)
                calls.append(ToolCall(id=block.id, name=block.name, input=inp))
        stop = resp.stop_reason or "end_turn"
        if stop == "refusal":
            texts = ["I can't help with that request."]
        return Turn(
            text="\n".join(texts).strip(),
            tool_calls=calls if stop == "tool_use" else [],
            stop_reason=stop,
            usage=self._usage(resp),
            model=getattr(resp, "model", self.model),
            raw_assistant=resp.content,
        )

    def append_turn(self, messages: list[Any], turn: Turn, outcomes: list[ToolOutcome]) -> None:
        # Append the full assistant content unchanged (thinking blocks included), then every tool result in ONE
        # user message so parallel tool calls stay paired.
        messages.append({"role": "assistant", "content": turn.raw_assistant})
        messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": o.call.id, "content": o.content, "is_error": o.is_error}
                    for o in outcomes
                ],
            }
        )

    # ------------------------------------------------------------------ documents
    def extract_json(self, system: str, content_blocks: list[dict], schema: dict) -> tuple[dict, Usage, str]:
        resp = self._create(
            system=system,
            messages=[{"role": "user", "content": content_blocks}],
            output_config_extra={"format": {"type": "json_schema", "schema": schema}},
        )
        if resp.stop_reason == "refusal":
            raise ProviderError("The AI provider declined to process this document.", kind="refusal")
        if resp.stop_reason == "max_tokens":
            raise ProviderError("Document too long to extract in one pass.", kind="too_long")
        text = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise ProviderError("AI returned malformed extraction output.", retryable=True, kind="bad_output") from e
        return data, self._usage(resp), getattr(resp, "model", self.model)
