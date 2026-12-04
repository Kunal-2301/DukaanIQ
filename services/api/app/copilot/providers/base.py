"""Provider-neutral LLM interface. The copilot loop, tools, auditing and permissions live outside the provider, so a
provider only translates between this interface and its own API."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class ToolOutcome:
    call: ToolCall
    content: str  # JSON text given back to the model
    is_error: bool = False


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def add(self, other: Usage) -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.cache_write_tokens += other.cache_write_tokens


@dataclass
class Turn:
    text: str
    tool_calls: list[ToolCall]
    stop_reason: str  # end_turn | tool_use | max_tokens | refusal | error
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    raw_assistant: Any = None  # provider-native assistant content, appended back unchanged


class ProviderError(Exception):
    """Provider failed (network, auth, rate limit). Message is safe to show to users."""

    def __init__(self, message: str, *, retryable: bool = False, kind: str = "error"):
        super().__init__(message)
        self.retryable, self.kind = retryable, kind


class LLMProvider(Protocol):
    name: str
    model: str
    is_ai: bool  # False for the rule-based assistant (UI labels it as "not AI")

    def start(self, history: list[tuple[str, str]], user_text: str) -> list[Any]:
        """Build provider-native messages from prior (role, text) pairs plus the new user message."""

    def respond(self, system: str, messages: list[Any], tools: list[ToolSpec]) -> Turn: ...

    def append_turn(self, messages: list[Any], turn: Turn, outcomes: list[ToolOutcome]) -> None:
        """Append the assistant turn and all tool results (in one message) to `messages`."""

    def extract_json(self, system: str, content_blocks: list[dict], schema: dict) -> tuple[dict, Usage, str]:
        """Structured extraction from documents (PDF/image/text). Returns (data, usage, model)."""
