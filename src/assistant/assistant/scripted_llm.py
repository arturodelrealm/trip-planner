"""LLMClient that plays back prepared replies, for deterministic tests and evaluations."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from assistant.llm import LLMError, Message, Reply, ToolSpec

# A step is a fixed reply, an error to raise, or a function of what the model would see.
Step = Reply | LLMError | Callable[[Sequence[Message], Sequence[ToolSpec]], Reply]


@dataclass(frozen=True)
class Request:
    messages: tuple[Message, ...]
    tools: tuple[ToolSpec, ...]


@dataclass
class ScriptedLLM:
    steps: list[Step]
    requests: list[Request] = field(default_factory=list)

    async def complete(self, messages: Sequence[Message], tools: Sequence[ToolSpec]) -> Reply:
        self.requests.append(Request(tuple(messages), tuple(tools)))
        if not self.steps:
            raise AssertionError("The scripted model ran out of replies.")
        step = self.steps.pop(0)
        if isinstance(step, LLMError):
            raise step
        if isinstance(step, Reply):
            return step
        return step(messages, tools)
