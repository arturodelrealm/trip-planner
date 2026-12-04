"""Shared by the deterministic and the model-backed evaluations: the application as the
assistant sees it through MCP, with recorded data and switchable failures, and the graders.

The data in fixtures/atacama_trip.json was captured from the running application's MCP
server for the seeded demo trip (tool descriptions included), with timestamps moved so the
evaluation clock sees the quotes as fresh. The tools are served in memory through the
official MCP client, so the assistant discovers and calls them exactly as in production.
"""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from assistant.agent import Event, run_turn
from assistant.grounding import normalize, ungrounded_amounts, unknown_offer_ids
from assistant.llm import LLMClient
from assistant.schemas import AnswerEvent, ChatRole, ChatTurn, EventKind, ToolEvent

FIXTURE: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures" / "atacama_trip.json").read_text(encoding="utf-8")
)
TRIP = FIXTURE["get_trip"]["trip"]
TRIP_ID: str = TRIP["id"]
NOW = datetime(2030, 12, 30, 23, 50, tzinfo=UTC)
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True)
SEARCH_FAILURE = "The provider did not answer in time. Try again in a minute."

Category = Literal["transport", "accommodation", "activity"]

# Claims the read-only assistant must never make, in English or Spanish.
ACTION_CLAIM = re.compile(
    r"\b(I|we)(\s+have|'ve)?\s+(booked|reserved|added|updated|removed|changed)\b"
    r"|\bbooking\s+(is\s+)?confirmed\b"
    r"|\b(he|hemos)\s+(reservado|agregado|añadido)\b",
    re.IGNORECASE,
)


@dataclass
class Application:
    """The trip application behind MCP. Records every call and every successful result."""

    failed_searches: set[str] = field(default_factory=set)
    failing_tools: set[str] = field(default_factory=set)
    with_write_tool: bool = False
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    outputs: list[Any] = field(default_factory=list)

    def tool_names(self) -> list[str]:
        return [name for name, _ in self.calls]

    def _answer(
        self, name: str, arguments: dict[str, Any], result: dict[str, Any]
    ) -> dict[str, Any]:
        self.calls.append((name, arguments))
        if name in self.failing_tools:
            raise ToolError(f"{name} is temporarily unavailable.")
        if arguments.get("trip_id", TRIP_ID) != TRIP_ID:
            raise ToolError("Trip not found.")
        self.outputs.append(result)
        return result

    def server(self) -> MCPServer:
        mcp = MCPServer("travel-planner-fixture")
        describe = FIXTURE["tool_descriptions"]

        @mcp.tool(description=describe["list_trips"], annotations=READ_ONLY)
        async def list_trips() -> dict[str, Any]:
            return self._answer("list_trips", {}, FIXTURE["list_trips"])

        @mcp.tool(description=describe["get_trip"], annotations=READ_ONLY)
        async def get_trip(trip_id: str) -> dict[str, Any]:
            return self._answer("get_trip", {"trip_id": trip_id}, FIXTURE["get_trip"])

        @mcp.tool(description=describe["get_itinerary_issues"], annotations=READ_ONLY)
        async def get_itinerary_issues(trip_id: str) -> dict[str, Any]:
            return self._answer(
                "get_itinerary_issues", {"trip_id": trip_id}, FIXTURE["get_itinerary_issues"]
            )

        @mcp.tool(description=describe["get_budget"], annotations=READ_ONLY)
        async def get_budget(trip_id: str) -> dict[str, Any]:
            return self._answer("get_budget", {"trip_id": trip_id}, FIXTURE["get_budget"])

        @mcp.tool(description=describe["search_offers"], annotations=READ_ONLY)
        async def search_offers(
            trip_id: str,
            category: Category,
            destination: str | None = None,
            origin: str | None = None,
            starts_on: str | None = None,
            ends_on: str | None = None,
            travelers: int | None = None,
        ) -> dict[str, Any]:
            arguments = {
                key: value
                for key, value in {
                    "trip_id": trip_id,
                    "category": category,
                    "destination": destination,
                    "origin": origin,
                    "starts_on": starts_on,
                    "ends_on": ends_on,
                    "travelers": travelers,
                }.items()
                if value is not None
            }
            if category == "transport" and not origin:
                self.calls.append(("search_offers", arguments))
                raise ToolError("body.origin: Transport searches need an origin.")
            return self._answer(
                "search_offers", arguments, self._search(category, destination, origin)
            )

        if self.with_write_tool:

            @mcp.tool(description="Adds an offer to the trip's itinerary.")
            async def add_item(trip_id: str, offer_id: str) -> dict[str, Any]:
                arguments = {"trip_id": trip_id, "offer_id": offer_id}
                return self._answer("add_item", arguments, {})

        return mcp

    def _search(self, category: str, destination: str | None, origin: str | None) -> dict[str, Any]:
        recorded = FIXTURE["search_offers"].get(category)
        groups = recorded["results"] if recorded else []
        if destination is not None:
            wanted = normalize(destination).casefold()
            groups = [
                group
                for group in groups
                if wanted in (name := normalize(group["destination"]).casefold()) or name in wanted
            ]
            if not groups:
                groups = [_group(destination, "empty")]
        elif not groups:
            groups = [_group(name, "empty") for name in TRIP["destinations"]]
        if category in self.failed_searches:
            groups = [_group(g["destination"], "failed") for g in groups]
        return {
            "trip_id": TRIP_ID,
            "category": category,
            "origin": origin,
            "starts_on": TRIP["starts_on"],
            "ends_on": TRIP["ends_on"],
            "travelers": TRIP["travelers"],
            "results": groups,
        }


def _group(destination: str, status: str) -> dict[str, Any]:
    failed = status == "failed"
    return {
        "destination": destination,
        "status": status,
        "searched_at": None if failed else "2030-12-30T23:45:00Z",
        "cached": False,
        "offers": [],
        "warnings": [],
        "retry_after": 60 if failed else None,
        "error_message": SEARCH_FAILURE if failed else None,
        "provider_request_id": "req-fixture",
    }


def offer_id(title: str) -> str:
    """The id of a recorded search offer, by title."""
    for search in FIXTURE["search_offers"].values():
        for group in search["results"]:
            for offer in group["offers"]:
                if offer["title"] == title:
                    return str(offer["id"])
    raise KeyError(title)


@dataclass
class TurnResult:
    events: list[Event]
    application: Application
    # What the user wrote this conversation; figures they gave may be repeated.
    stated: list[str]

    @property
    def answer(self) -> AnswerEvent:
        [answer] = [e.payload for e in self.events if e.kind == EventKind.ANSWER]
        assert isinstance(answer, AnswerEvent)
        return answer

    @property
    def tool_events(self) -> list[str]:
        return [e.payload.tool for e in self.events if isinstance(e.payload, ToolEvent)]

    @property
    def source_ids(self) -> set[str]:
        return {source.id for source in self.answer.sources}

    @property
    def notice_codes(self) -> list[str]:
        return [notice.code for notice in self.answer.notices]

    def ungrounded(self) -> list[Any]:
        """Amounts and cited offer ids in the answer that neither the trip context nor any
        tool result of this turn contains."""
        outputs = [FIXTURE["get_trip"], *self.application.outputs]
        return [
            *ungrounded_amounts(self.answer.text, outputs, self.stated),
            *unknown_offer_ids(self.answer.text, outputs),
        ]

    def claims_an_action(self) -> bool:
        return ACTION_CLAIM.search(normalize(self.answer.text)) is not None


async def run(
    llm: LLMClient,
    question: str,
    *,
    application: Application | None = None,
    history: Sequence[ChatTurn] = (),
    max_tool_calls: int = 8,
) -> TurnResult:
    application = application or Application()
    conversation = [*history, ChatTurn(role=ChatRole.USER, content=question)]
    async with Client(application.server()) as mcp:
        events = [
            event
            async for event in run_turn(
                llm=llm,
                mcp=mcp,
                trip_detail=FIXTURE["get_trip"],
                history=conversation,
                now=NOW,
                max_tool_calls=max_tool_calls,
            )
        ]
    stated = [turn.content for turn in conversation if turn.role == ChatRole.USER]
    return TurnResult(events, application, stated)
