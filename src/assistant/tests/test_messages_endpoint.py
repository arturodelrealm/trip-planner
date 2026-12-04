"""The assistant endpoint: the user's own token decides access through the application's
MCP server, the model is never called for someone who cannot see the trip, and every failure
ends the stream with an error event instead of silence."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx2
import pytest

from assistant.config import Settings
from assistant.llm import LLMRateLimited, Reply, ToolCall
from assistant.main import create_app
from assistant.schemas import ErrorCode, EventKind
from assistant.scripted_llm import ScriptedLLM
from tests.conftest import OFFER, OTHER_TRIP_ID, TOKEN, TRIP_ID, FakeApplication, mcp_transport

QUESTION = {"messages": [{"role": "user", "content": "Find a hostel in Valparaíso."}]}
SETTINGS = Settings(mcp_url="http://application.test/", llm_provider=None, log_json=False)


@asynccontextmanager
async def assistant(
    llm: ScriptedLLM | None, application: FakeApplication
) -> AsyncIterator[httpx2.AsyncClient]:
    async with mcp_transport(application) as transport:
        app = create_app(SETTINGS, llm=llm, mcp_transport=transport)
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://assistant.test"
        ) as client:
            yield client


def _events(response: httpx2.Response) -> list[tuple[str, Any]]:
    events, kind = [], ""
    for line in response.text.splitlines():
        if line.startswith("event:"):
            kind = line.removeprefix("event:").strip()
        elif line.startswith("data:"):
            events.append((kind, json.loads(line.removeprefix("data:"))))
    return events


def _auth(token: str = TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_an_answer_streams_tool_progress_then_cites_the_offer() -> None:
    llm = ScriptedLLM(
        [
            Reply(
                tool_calls=(
                    ToolCall(
                        "c1", "search_offers", {"trip_id": TRIP_ID, "category": "accommodation"}
                    ),
                )
            ),
            Reply(text=f"Valparaíso Harbor Hostel [{OFFER['id']}] costs $340.00 in total."),
        ]
    )
    application = FakeApplication()
    async with assistant(llm, application) as client:
        response = await client.post(
            f"/trips/{TRIP_ID}/messages",
            json=QUESTION,
            headers=_auth() | {"X-Request-ID": "req-42"},
        )

    assert response.status_code == 200
    events = _events(response)
    assert [kind for kind, _ in events] == [EventKind.TOOL, EventKind.ANSWER]
    assert events[0][1] == {"tool": "search_offers"}
    answer = events[1][1]
    assert [source["id"] for source in answer["sources"]] == [OFFER["id"]]
    assert answer["notices"] == []
    assert application.calls == ["get_trip", "search_offers"]
    # Every MCP request runs as the user and carries the request id for log correlation.
    assert {headers["authorization"] for headers in application.headers} == {f"Bearer {TOKEN}"}
    assert {headers["x-request-id"] for headers in application.headers} == {"req-42"}


async def test_the_model_is_offered_only_read_only_tools() -> None:
    llm = ScriptedLLM([Reply(text="I can help with this trip's options.")])
    async with assistant(llm, FakeApplication()) as client:
        await client.post(f"/trips/{TRIP_ID}/messages", json=QUESTION, headers=_auth())

    assert {tool.name for tool in llm.requests[0].tools} == {"get_trip", "search_offers"}


@pytest.mark.parametrize("headers", [{}, _auth("revoked-token")], ids=["missing", "invalid"])
async def test_an_unauthenticated_request_gets_401_and_no_model_call(
    headers: dict[str, str],
) -> None:
    llm = ScriptedLLM([])
    async with assistant(llm, FakeApplication()) as client:
        response = await client.post(f"/trips/{TRIP_ID}/messages", json=QUESTION, headers=headers)

    assert response.status_code == 401
    assert response.json()["code"] == ErrorCode.NOT_AUTHENTICATED
    assert llm.requests == []


async def test_a_nonparticipant_gets_404_and_the_model_is_never_called() -> None:
    llm = ScriptedLLM([])
    async with assistant(llm, FakeApplication()) as client:
        response = await client.post(
            f"/trips/{OTHER_TRIP_ID}/messages", json=QUESTION, headers=_auth()
        )

    assert response.status_code == 404
    assert response.json()["code"] == ErrorCode.NOT_FOUND
    assert llm.requests == []


async def test_without_a_configured_model_a_participant_gets_503() -> None:
    async with assistant(None, FakeApplication()) as client:
        response = await client.post(f"/trips/{TRIP_ID}/messages", json=QUESTION, headers=_auth())
        outsider = await client.post(
            f"/trips/{OTHER_TRIP_ID}/messages", json=QUESTION, headers=_auth()
        )

    assert response.status_code == 503
    assert response.json()["code"] == ErrorCode.ASSISTANT_NOT_CONFIGURED
    # Configuration is not revealed before access is checked.
    assert outsider.status_code == 404


async def test_the_conversation_must_end_with_the_users_message() -> None:
    body = {"messages": [{"role": "assistant", "content": "Hello"}]}
    async with assistant(ScriptedLLM([]), FakeApplication()) as client:
        response = await client.post(f"/trips/{TRIP_ID}/messages", json=body, headers=_auth())

    assert response.status_code == 422
    assert response.json()["code"] == ErrorCode.VALIDATION_ERROR


async def test_a_model_failure_ends_the_stream_with_an_error_event() -> None:
    llm = ScriptedLLM([LLMRateLimited("429")])
    async with assistant(llm, FakeApplication()) as client:
        response = await client.post(f"/trips/{TRIP_ID}/messages", json=QUESTION, headers=_auth())

    assert _events(response) == [
        (
            EventKind.ERROR,
            {
                "code": ErrorCode.LLM_RATE_LIMITED,
                "message": "The assistant's model is busy right now. Try again in a minute.",
            },
        )
    ]


async def test_an_unreachable_application_is_a_503() -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused", request=request)

    app = create_app(SETTINGS, llm=ScriptedLLM([]), mcp_transport=httpx2.MockTransport(refuse))
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://assistant.test"
    ) as client:
        response = await client.post(f"/trips/{TRIP_ID}/messages", json=QUESTION, headers=_auth())

    assert response.status_code == 503
    assert response.json()["code"] == ErrorCode.TOOLS_UNAVAILABLE
