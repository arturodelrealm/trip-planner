"""The LLM extension point: our message and tool types in, our reply type out. Vendor SDK
types and errors never cross this module's interface."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from assistant.config import LLMProviderKind, Settings


class Role(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class Message:
    role: Role
    content: str = ""
    # Set on assistant messages that request tools.
    tool_calls: tuple[ToolCall, ...] = ()
    # Set on tool messages: the call this result answers.
    tool_call_id: str | None = None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    # JSON Schema of the arguments.
    parameters: dict[str, Any]


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class Reply:
    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    usage: Usage = field(default_factory=Usage)


class LLMError(Exception):
    """Base of the errors an LLMClient raises instead of returning an empty reply."""


class LLMUnavailable(LLMError):
    """The model could not be reached, timed out, or refused the credentials."""


class LLMRateLimited(LLMError):
    """The vendor's rate limit or quota is exhausted for now."""


class LLMInvalidResponse(LLMError):
    """The vendor answered, but not with a usable reply (for example malformed tool calls)."""


class LLMClient(Protocol):
    async def complete(self, messages: Sequence[Message], tools: Sequence[ToolSpec]) -> Reply:
        """One model step. With no tools, the reply is text only."""
        ...


def build_llm_client(settings: Settings) -> LLMClient | None:
    """The one place that reads LLM_PROVIDER. None when no provider or no API key is
    configured, so a copied .env.example reports "not configured" instead of a vendor 401."""
    if settings.llm_provider is None or not settings.llm_api_key.get_secret_value():
        return None
    match settings.llm_provider:
        case LLMProviderKind.OPENAI_COMPATIBLE:
            # Imported here: the implementation imports this module's types.
            from assistant.openai_compatible import OpenAICompatibleClient

            return OpenAICompatibleClient(
                base_url=settings.llm_base_url,
                api_key=settings.llm_api_key.get_secret_value(),
                model=settings.llm_model,
                timeout_seconds=settings.llm_timeout_seconds,
                max_retries=settings.llm_max_retries,
            )
