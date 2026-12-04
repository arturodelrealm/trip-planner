"""Every LLMClient implementation returns our reply type and raises our errors, never a
vendor type or an empty reply. The OpenAI-compatible client runs against a fake vendor."""

import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr

from assistant.config import LLMProviderKind, Settings
from assistant.llm import (
    LLMClient,
    LLMError,
    LLMInvalidResponse,
    LLMRateLimited,
    LLMUnavailable,
    Message,
    Reply,
    Role,
    ToolCall,
    ToolSpec,
    Usage,
    build_llm_client,
)
from assistant.openai_compatible import OpenAICompatibleClient
from assistant.scripted_llm import ScriptedLLM

SEARCH = ToolSpec(
    name="search_offers",
    description="Search offers",
    parameters={"type": "object", "properties": {"category": {"type": "string"}}},
)
CALL = ToolCall(id="call-1", name="search_offers", arguments={"category": "activity"})
TEXT = Reply(text="Here are two options.", usage=Usage(12, 5))
TOOL_REQUEST = Reply(tool_calls=(CALL,), usage=Usage(12, 5))
MESSAGES = [Message(Role.SYSTEM, "Be brief."), Message(Role.USER, "Find an activity.")]


def _completion(message: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 0,
        "model": "test-model",
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
    }


VENDOR_ANSWERS: dict[str, tuple[int, dict[str, Any]]] = {
    "text": (200, _completion({"role": "assistant", "content": TEXT.text})),
    "tool_call": (
        200,
        _completion(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": CALL.id,
                        "type": "function",
                        "function": {"name": CALL.name, "arguments": json.dumps(CALL.arguments)},
                    }
                ],
            }
        ),
    ),
    "malformed_tool_call": (
        200,
        _completion(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {"name": "search_offers", "arguments": "{not json"},
                    }
                ],
            }
        ),
    ),
    "rate_limited": (429, {"error": {"message": "Rate limit reached", "type": "rate_limit"}}),
    "unavailable": (503, {"error": {"message": "Overloaded", "type": "server_error"}}),
    "rejected_tool_call": (400, {"error": {"message": "tool_use_failed", "type": "invalid"}}),
}

SCRIPTED_ANSWERS: dict[str, Reply | LLMError] = {
    "text": TEXT,
    "tool_call": TOOL_REQUEST,
    "malformed_tool_call": LLMInvalidResponse("invalid arguments"),
    "rate_limited": LLMRateLimited("rate limited"),
    "unavailable": LLMUnavailable("unavailable"),
    "rejected_tool_call": LLMInvalidResponse("rejected"),
}

Factory = Callable[[str], LLMClient]


def _openai_compatible(scenario: str) -> LLMClient:
    status, body = VENDOR_ANSWERS[scenario]
    transport = httpx2.MockTransport(lambda _request: httpx2.Response(status, json=body))
    return OpenAICompatibleClient(
        base_url="http://vendor.test/v1",
        api_key="test-key",
        model="test-model",
        timeout_seconds=5,
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=transport),
    )


def _scripted(scenario: str) -> LLMClient:
    return ScriptedLLM([SCRIPTED_ANSWERS[scenario]])


@pytest.fixture(params=[_openai_compatible, _scripted], ids=["openai_compatible", "scripted"])
def make_client(request: pytest.FixtureRequest) -> Factory:
    factory: Factory = request.param
    return factory


async def test_a_text_answer_is_returned_with_its_usage(make_client: Factory) -> None:
    reply = await make_client("text").complete(MESSAGES, [SEARCH])

    assert reply == TEXT


async def test_a_tool_request_is_returned_as_our_tool_call(make_client: Factory) -> None:
    reply = await make_client("tool_call").complete(MESSAGES, [SEARCH])

    assert reply.tool_calls == (CALL,)
    assert reply.text == ""


@pytest.mark.parametrize(
    ("scenario", "error"),
    [
        ("rate_limited", LLMRateLimited),
        ("unavailable", LLMUnavailable),
        ("malformed_tool_call", LLMInvalidResponse),
        ("rejected_tool_call", LLMInvalidResponse),
    ],
)
async def test_vendor_failures_raise_our_errors(
    make_client: Factory, scenario: str, error: type[LLMError]
) -> None:
    with pytest.raises(error):
        await make_client(scenario).complete(MESSAGES, [SEARCH])


async def test_the_openai_compatible_request_carries_tools_and_the_tool_exchange() -> None:
    sent: list[dict[str, Any]] = []

    def vendor(request: httpx2.Request) -> httpx2.Response:
        sent.append(json.loads(request.content))
        return httpx2.Response(200, json=VENDOR_ANSWERS["text"][1])

    client = OpenAICompatibleClient(
        base_url="http://vendor.test/v1",
        api_key="test-key",
        model="test-model",
        timeout_seconds=5,
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(vendor)),
    )
    exchange = [
        *MESSAGES,
        Message(Role.ASSISTANT, tool_calls=(CALL,)),
        Message(Role.TOOL, '{"results": []}', tool_call_id=CALL.id),
    ]

    await client.complete(exchange, [SEARCH])
    await client.complete(exchange, [])

    with_tools, without_tools = sent
    assert with_tools["model"] == "test-model"
    assert with_tools["tools"][0]["function"]["name"] == "search_offers"
    assert with_tools["messages"][2]["tool_calls"][0]["function"] == {
        "name": "search_offers",
        "arguments": json.dumps(CALL.arguments),
    }
    assert with_tools["messages"][3] == {
        "role": "tool",
        "tool_call_id": "call-1",
        "content": '{"results": []}',
    }
    assert "tools" not in without_tools


def test_a_provider_without_an_api_key_counts_as_not_configured() -> None:
    settings = Settings(
        llm_provider=LLMProviderKind.OPENAI_COMPATIBLE,
        llm_base_url="https://api.groq.com/openai/v1",
        llm_model="openai/gpt-oss-120b",
        llm_api_key=SecretStr(""),
    )

    assert build_llm_client(settings) is None
