"""Any chat model LangChain supports (Claude, OpenAI, Gemini, ...) behind the copilot's provider interface.

The provider is chosen by configuration only: `LLM_PROVIDER` is a LangChain provider id (`anthropic`, `openai`,
`google_genai`, `google_vertexai`, `azure_openai`, `bedrock_converse`, `ollama`, `groq`, `mistralai`, ...), `LLM_MODEL`
the model id. The copilot service, the tool registry and document extraction never see provider-specific types: this
adapter converts the tool loop to LangChain messages (`HumanMessage` / `AIMessage` with `tool_calls` / `ToolMessage`)
and normalises stop reasons, token usage and errors.

Installed integrations (`pip install 'dukaaniq-api[ai]'`): langchain-anthropic, langchain-openai,
langchain-google-genai. Other providers need their `langchain-<provider>` package.

Provider-specific behaviour kept on purpose:
* anthropic: strict tool schemas, automatic prompt caching (`cache_control`), `output_config.effort`
  (`ANTHROPIC_EFFORT`), server-side refusal fallback (`ANTHROPIC_FALLBACKS`).
* everyone else: plain function calling (OpenAI strict mode would reject our optional tool fields). OpenAI and Gemini
  cache prompt prefixes automatically and report the cached tokens, which the usage ledger records.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterator
from typing import Any

import structlog

from app.copilot.providers.base import ProviderError, ToolCall, ToolOutcome, ToolSpec, Turn, Usage
from app.core.config import Settings

log = structlog.get_logger()

FALLBACK_BETA = "server-side-fallback-2026-07-01"
DEFAULT_MODELS = {"anthropic": "claude-opus-5-5"}
# The environment variable(s) each platform's LangChain integration takes its key from (the first name is the one
# the integration reads itself; later names are accepted aliases). Keys normally live in .env under these names
# (see core.config.export_credentials); LLM_API_KEY overrides. Platforms that authenticate differently (ollama: none;
# bedrock*: AWS credentials; google_vertexai: Google application credentials) are not checked here.
KEY_ENV: dict[str, tuple[str, ...]] = {
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "google_genai": ("GOOGLE_API_KEY", "GEMINI_API_KEY"),
    "azure_openai": ("AZURE_OPENAI_API_KEY",),
    "groq": ("GROQ_API_KEY",),
    "mistralai": ("MISTRAL_API_KEY",),
    "deepseek": ("DEEPSEEK_API_KEY",),
    "xai": ("XAI_API_KEY",),
    "fireworks": ("FIREWORKS_API_KEY",),
    "together": ("TOGETHER_API_KEY",),
    "cohere": ("COHERE_API_KEY",),
    "perplexity": ("PPLX_API_KEY", "PERPLEXITY_API_KEY"),
    "openrouter": ("OPENROUTER_API_KEY",),
    "nvidia": ("NVIDIA_API_KEY",),
    "upstage": ("UPSTAGE_API_KEY",),
    "huggingface": ("HUGGINGFACEHUB_API_TOKEN", "HF_TOKEN"),
}
COMMON_KWARGS = {"anthropic", "openai", "google_genai"}
INTEGRATION_PACKAGES = {
    "google_genai": "langchain-google-genai",
    "google_vertexai": "langchain-google-vertexai",
    "azure_openai": "langchain-openai",
    "bedrock_converse": "langchain-aws",
}

# LangChain's provider-neutral `normalized_finish_reason` -> the copilot's stop reasons.
_STOP = {
    "stop": "end_turn",
    "tool_call": "tool_use",
    "length": "max_tokens",
    "context_exceeded": "max_tokens",
    "refusal": "refusal",
    "content_filter": "refusal",
    "error": "error",
}
# Raw provider values, for integrations that do not set the normalized field.
_RAW_STOP = {
    "end_turn": "end_turn",
    "stop_sequence": "end_turn",
    "stop": "end_turn",
    "tool_use": "tool_use",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "max_tokens": "max_tokens",
    "length": "max_tokens",
    "refusal": "refusal",
    "content_filter": "refusal",
    "safety": "refusal",
}


def build_chat_model(settings: Settings) -> tuple[Any, str]:
    """(LangChain chat model, model id) for the configured provider. Raises ProviderError(kind="config")."""
    provider = settings.llm_provider
    model = settings.llm_model or DEFAULT_MODELS.get(provider, "")
    if not model:
        raise ProviderError(f"Set LLM_MODEL to a model id for provider '{provider}'.", kind="config")
    kw: dict[str, Any] = {}
    if provider in COMMON_KWARGS:
        kw.update(
            max_tokens=settings.llm_max_tokens, timeout=settings.llm_timeout_seconds, max_retries=settings.llm_max_retries
        )
    names = KEY_ENV.get(provider, ())
    if settings.llm_api_key:
        kw["api_key"] = settings.llm_api_key
    elif names:
        found = next((n for n in names if os.environ.get(n)), None)
        if found is None:
            raise ProviderError(f"No API key for '{provider}': set {names[0]} (or LLM_API_KEY) in .env.", kind="config")
        if found != names[0]:  # an alias the integration may not read itself
            kw["api_key"] = os.environ[found]
    if settings.llm_base_url:
        kw["base_url"] = settings.llm_base_url
    if provider == "anthropic":
        kw["reasoning_effort"] = settings.anthropic_effort
        if settings.anthropic_fallbacks:
            kw["betas"] = [FALLBACK_BETA]
            kw["model_kwargs"] = {"fallbacks": "default"}
    kw.update(settings.llm_options)
    try:
        from langchain.chat_models import init_chat_model
    except ImportError as e:  # pragma: no cover - optional dependency group "ai"
        raise ProviderError("LangChain is not installed (pip install 'dukaaniq-api[ai]').", kind="config") from e
    try:
        return init_chat_model(model, model_provider=provider, **kw), model
    except ImportError as e:
        pkg = INTEGRATION_PACKAGES.get(provider, f"langchain-{provider.replace('_', '-')}")
        raise ProviderError(f"The LangChain integration for '{provider}' is not installed ({pkg}).", kind="config") from e
    except ValueError as e:
        raise ProviderError(f"AI provider configuration is invalid: {e}", kind="config") from e
    except Exception as e:  # e.g. an SDK refusing to build a client
        raise ProviderError(f"AI provider could not be set up ({type(e).__name__}): {e}"[:300], kind="config") from e


def credential_fingerprint(provider: str) -> str:
    """Changes when the provider's key in the environment changes (cache key; never the key itself)."""
    raw = "\0".join(os.environ.get(n, "") for n in KEY_ENV.get(provider, ()))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _status(exc: BaseException) -> int | None:
    for attr in ("status_code", "code", "status"):
        v = getattr(exc, attr, None)
        if isinstance(v, int) and 100 <= v < 600:
            return v
    v = getattr(getattr(exc, "response", None), "status_code", None)
    return v if isinstance(v, int) else None


def map_error(exc: Exception, provider: str, model: str) -> ProviderError:
    """Provider SDK exceptions -> ProviderError, by HTTP status / class name (works for any LangChain integration)."""
    chain: list[BaseException] = []
    cur: BaseException | None = exc
    while cur is not None and cur not in chain and len(chain) < 6:
        chain.append(cur)
        cur = cur.__cause__ or cur.__context__
    status = next((s for s in map(_status, chain) if s), None)
    names = " ".join(type(c).__name__ for c in chain)
    # Structured-output helpers (e.g. OpenAI's parse) raise on refusal / truncation instead of returning a message.
    if "ContentFilter" in names or "Refusal" in names:
        return ProviderError("The AI provider declined to process this request.", kind="refusal")
    if "LengthFinishReason" in names:
        return ProviderError("The output limit was reached before the answer was complete.", kind="too_long")
    if status in (401, 403):
        return ProviderError(f"AI provider rejected the credentials. Check the API key for '{provider}'.", kind="auth")
    if status == 404:
        return ProviderError(f"AI model '{model}' was not found at '{provider}'.", kind="config")
    if status == 429:
        return ProviderError("AI provider is rate limiting requests. Try again shortly.", retryable=True, kind="rate_limit")
    if status in (400, 413, 422):
        return ProviderError(f"AI request was rejected: {str(exc)[:200]}", kind="bad_request")
    if status and status >= 500:
        return ProviderError(f"AI provider error ({status}). Try again later.", retryable=True, kind="server")
    if any(w in names for w in ("Connection", "Connect", "Timeout", "Network")):
        return ProviderError("Cannot reach the AI provider (network).", retryable=True, kind="network")
    log.warning("llm.unmapped_error", provider=provider, error=type(exc).__name__, message=str(exc)[:300])
    return ProviderError(f"AI provider call failed ({type(exc).__name__}).", kind="error")


def usage_of(msg: Any) -> Usage:
    """LangChain usage_metadata counts *all* input tokens; the ledger prices uncached / cache-read / cache-write apart."""
    um = getattr(msg, "usage_metadata", None) or {}
    details = um.get("input_token_details") or {}
    cache_read = int(details.get("cache_read") or 0)
    cache_write = sum(
        int(details.get(k) or 0) for k in ("cache_creation", "ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens")
    )
    total_in = int(um.get("input_tokens") or 0)
    return Usage(
        input_tokens=max(total_in - cache_read - cache_write, 0),
        output_tokens=int(um.get("output_tokens") or 0),
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
    )


def _text_of(msg: Any) -> str:
    """Text of a message or chunk, whichever form the integration uses (str content or content blocks)."""
    t = msg.text  # a str (property) in current langchain-core; a method in older releases
    if isinstance(t, str):
        return str(t)
    return str(t() if callable(t) else t or "")


def stop_of(msg: Any) -> str:
    meta = getattr(msg, "response_metadata", None) or {}
    norm = meta.get("normalized_finish_reason")
    if norm:
        stop = _STOP.get(norm, "end_turn")
    else:
        raw = str(meta.get("stop_reason") or meta.get("finish_reason") or "").lower()
        stop = _RAW_STOP.get(raw, "end_turn")
    has_calls = bool(getattr(msg, "tool_calls", None) or getattr(msg, "invalid_tool_calls", None))
    if stop == "end_turn" and has_calls:
        return "tool_use"
    if stop == "tool_use" and not has_calls:
        return "end_turn"
    return stop


class LangChainProvider:
    is_ai = True

    def __init__(self, settings: Settings, chat_model: Any = None, model: str | None = None):
        """`chat_model` lets tests inject a fake LangChain chat model; production builds one from settings."""
        self.name = settings.llm_provider
        if chat_model is None:
            chat_model, model = build_chat_model(settings)
        self.chat = chat_model
        self.model = model or getattr(chat_model, "model_name", None) or getattr(chat_model, "model", "") or "unknown"
        self.strict_tools = self.name == "anthropic"
        self.call_kwargs: dict[str, Any] = {"cache_control": {"type": "ephemeral"}} if self.name == "anthropic" else {}

    # ------------------------------------------------------------------ chat
    def start(self, history: list[tuple[str, str]], user_text: str) -> list[Any]:
        from langchain_core.messages import AIMessage, HumanMessage

        msgs: list[Any] = []
        for role, text in history:
            if text and role == "user":
                msgs.append(HumanMessage(content=text))
            elif text and role == "assistant":
                msgs.append(AIMessage(content=text))
        msgs.append(HumanMessage(content=user_text))
        return msgs

    def _invoke(self, runnable: Any, messages: list[Any], **kw: Any) -> Any:
        try:
            return runnable.invoke(messages, **kw)
        except ProviderError:
            raise
        except Exception as e:
            raise map_error(e, self.name, self.model) from e

    def _bind(self, tools: list[ToolSpec]) -> Any:
        strict = {"strict": True} if self.strict_tools else {}
        defs = [
            {
                "type": "function",
                "function": {"name": t.name, "description": t.description, "parameters": t.input_schema, **strict},
            }
            for t in tools
        ]
        try:
            if not defs:
                return self.chat
            if self.strict_tools:
                return self.chat.bind_tools(defs, strict=True)
            return self.chat.bind_tools(defs)
        except Exception as e:
            raise map_error(e, self.name, self.model) from e

    def _turn(self, msg: Any) -> Turn:
        stop = stop_of(msg)
        calls = [
            ToolCall(id=c["id"] or f"call_{i}", name=c["name"], input=dict(c["args"] or {}))
            for i, c in enumerate(msg.tool_calls)
        ]
        # Malformed tool arguments still need a tool result (the provider pairs every call with one): passing the raw
        # text as an unknown field makes run_tool answer "invalid_input", which the model can correct.
        calls += [
            ToolCall(
                id=c.get("id") or f"bad_{i}", name=c.get("name") or "unknown", input={"_malformed_arguments": c.get("args")}
            )
            for i, c in enumerate(getattr(msg, "invalid_tool_calls", None) or [])
        ]
        text = _text_of(msg)
        if stop == "refusal":
            text = "I can't help with that request."
        return Turn(
            text=text.strip(),
            tool_calls=calls if stop == "tool_use" else [],
            stop_reason=stop,
            usage=usage_of(msg),
            model=(msg.response_metadata or {}).get("model_name") or self.model,
            raw_assistant=msg,
        )

    def respond(self, system: str, messages: list[Any], tools: list[ToolSpec]) -> Turn:
        from langchain_core.messages import SystemMessage

        bound = self._bind(tools)
        return self._turn(self._invoke(bound, [SystemMessage(content=system), *messages], **self.call_kwargs))

    def stream(self, system: str, messages: list[Any], tools: list[ToolSpec]) -> Iterator[str | Turn]:
        """Like `respond`, but yields the answer's text as it arrives, then the complete Turn (the chunks summed:
        tool calls, usage and stop reason come out the same as from `respond`)."""
        from langchain_core.messages import SystemMessage

        bound = self._bind(tools)
        full: Any = None
        try:
            for chunk in bound.stream([SystemMessage(content=system), *messages], **self.call_kwargs):
                full = chunk if full is None else full + chunk
                piece = _text_of(chunk)
                if piece:
                    yield piece
        except ProviderError:
            raise
        except Exception as e:
            raise map_error(e, self.name, self.model) from e
        if full is None:
            raise ProviderError("The AI provider returned no answer.", kind="error")
        yield self._turn(full)

    def append_turn(self, messages: list[Any], turn: Turn, outcomes: list[ToolOutcome]) -> None:
        # The provider's own AIMessage goes back unchanged (Claude thinking blocks / Gemini thought signatures kept),
        # then one ToolMessage per call so parallel calls stay paired.
        from langchain_core.messages import ToolMessage

        messages.append(turn.raw_assistant)
        for o in outcomes:
            messages.append(
                ToolMessage(
                    content=o.content, tool_call_id=o.call.id, name=o.call.name, status="error" if o.is_error else "success"
                )
            )

    # ------------------------------------------------------------------ documents
    def extract_json(self, system: str, content_blocks: list[dict], schema: dict) -> tuple[dict, Usage, str]:
        """Structured output against `schema` (LangChain standard file/image/text blocks in, dict out)."""
        from langchain_core.messages import HumanMessage, SystemMessage

        named = {"title": "supplier_document", "description": "Fields read from a supplier document", **schema}
        try:
            runnable = self.chat.with_structured_output(named, method="json_schema", include_raw=True)
        except Exception as e:
            raise map_error(e, self.name, self.model) from e
        out = self._invoke(
            runnable, [SystemMessage(content=system), HumanMessage(content=list[str | dict[Any, Any]](content_blocks))]
        )
        raw = out.get("raw")
        stop = stop_of(raw) if raw is not None else "end_turn"
        if stop == "refusal":
            raise ProviderError("The AI provider declined to process this document.", kind="refusal")
        if stop == "max_tokens":
            raise ProviderError("Document too long to extract in one pass.", kind="too_long")
        parsed = out.get("parsed")
        if isinstance(parsed, str):
            try:
                parsed = json.loads(parsed)
            except json.JSONDecodeError:
                parsed = None
        if not isinstance(parsed, dict):
            raise ProviderError("AI returned malformed extraction output.", retryable=True, kind="bad_output")
        model = ((raw.response_metadata or {}).get("model_name") if raw is not None else None) or self.model
        return parsed, usage_of(raw), model
