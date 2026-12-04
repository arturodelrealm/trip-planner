"""LLMClient over the OpenAI chat completions API. Many vendors expose it (OpenAI, Groq,
the Hugging Face router, Gemini, a local Ollama), so switching between them is configuration:
base URL, model, and key."""

import json
from collections.abc import Sequence
from typing import Any

import httpx2
import openai
from openai.types.chat import ChatCompletionMessageParam, ChatCompletionToolParam

from assistant.llm import (
    LLMInvalidResponse,
    LLMRateLimited,
    LLMUnavailable,
    Message,
    Reply,
    Role,
    ToolCall,
    ToolSpec,
    Usage,
)


class OpenAICompatibleClient:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float,
        max_retries: int = 2,
        http_client: httpx2.AsyncClient | None = None,
    ) -> None:
        self._model = model
        self._client = openai.AsyncOpenAI(
            base_url=base_url,
            api_key=api_key,
            timeout=timeout_seconds,
            max_retries=max_retries,
            http_client=http_client,
        )

    async def complete(self, messages: Sequence[Message], tools: Sequence[ToolSpec]) -> Reply:
        try:
            if tools:
                response = await self._client.chat.completions.create(
                    model=self._model,
                    messages=[_message(message) for message in messages],
                    tools=[_tool(tool) for tool in tools],
                )
            else:
                response = await self._client.chat.completions.create(
                    model=self._model, messages=[_message(message) for message in messages]
                )
        except openai.RateLimitError as exc:
            raise LLMRateLimited(str(exc)) from exc
        except (openai.BadRequestError, openai.UnprocessableEntityError) as exc:
            # Vendors answer 400 when the model produced a malformed tool call.
            raise LLMInvalidResponse(str(exc)) from exc
        except openai.APIError as exc:
            raise LLMUnavailable(str(exc)) from exc
        if not response.choices:
            raise LLMInvalidResponse("The model returned no choices.")
        message = response.choices[0].message
        usage = response.usage
        return Reply(
            text=message.content or "",
            tool_calls=tuple(_tool_call(call) for call in message.tool_calls or ()),
            usage=Usage(usage.prompt_tokens, usage.completion_tokens) if usage else Usage(),
        )


def _message(message: Message) -> ChatCompletionMessageParam:
    match message.role:
        case Role.SYSTEM:
            return {"role": "system", "content": message.content}
        case Role.USER:
            return {"role": "user", "content": message.content}
        case Role.TOOL:
            return {
                "role": "tool",
                "tool_call_id": message.tool_call_id or "",
                "content": message.content,
            }
        case Role.ASSISTANT:
            if not message.tool_calls:
                return {"role": "assistant", "content": message.content}
            return {
                "role": "assistant",
                "content": message.content or None,
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
                    }
                    for call in message.tool_calls
                ],
            }


def _tool(tool: ToolSpec) -> ChatCompletionToolParam:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters,
        },
    }


def _tool_call(call: Any) -> ToolCall:
    function = getattr(call, "function", None)
    if function is None:
        raise LLMInvalidResponse("The model requested a tool call that is not a function call.")
    try:
        arguments = json.loads(function.arguments or "{}")
    except json.JSONDecodeError as exc:
        raise LLMInvalidResponse(f"Tool call {function.name} has invalid JSON arguments.") from exc
    if not isinstance(arguments, dict):
        raise LLMInvalidResponse(f"Tool call {function.name} arguments are not an object.")
    return ToolCall(id=call.id, name=function.name, arguments=arguments)
