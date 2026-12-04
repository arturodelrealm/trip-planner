"""The MCP layer: only read-only tools, every call authenticated as the acting user, trip
access tied to membership, and failures reported as tool errors rather than empty results."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import httpx2
import pytest
from fastapi import FastAPI
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, TextContent
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.bookings.constants import BookingStatus
from app.core.errors import ErrorCode
from app.itinerary import queries as itinerary_queries
from app.planning.itinerary import IssueCode, PriceBasis
from app.provider.interface import Category, ProviderUnavailable, SearchQuery
from app.search.constants import SearchStatus
from app.trips.constants import TripRole
from app.trips.models import TripMember
from tests.conftest import (
    FrozenClock,
    SharedTrip,
    auth_headers,
    insert_booking,
    insert_item,
    login_token,
)
from tests.fake_provider import FakeTravelProvider, make_offer

READ_ONLY_TOOLS = {
    "list_trips",
    "get_trip",
    "get_itinerary_issues",
    "search_offers",
    "get_budget",
}

# Arguments for every trip-scoped tool; a new tool must be added here to be covered.
TRIP_TOOL_ARGUMENTS: dict[str, dict[str, Any]] = {
    "get_trip": {},
    "get_itinerary_issues": {},
    "get_budget": {},
    "search_offers": {"category": Category.ACCOMMODATION},
}


@pytest.fixture
def fake(app: FastAPI) -> FakeTravelProvider:
    provider = FakeTravelProvider()
    app.state.travel_provider = provider
    return provider


@asynccontextmanager
async def mcp_client(app: FastAPI, token: str) -> AsyncIterator[Client]:
    """The official MCP client against the in-process app, as the assistant connects.
    Entered inside each test so the session manager's task group opens and closes in the
    same task."""
    http = httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {token}"},
    )
    async with (
        app.router.lifespan_context(app),
        http,
        Client(streamable_http_client("http://test/mcp/", http_client=http)) as client,
    ):
        yield client


async def _token(client: httpx.AsyncClient, username: str) -> str:
    return await login_token(client, username, f"{username}-demo")


def _text(result: CallToolResult) -> str:
    return "".join(block.text for block in result.content if isinstance(block, TextContent))


def _structured(result: CallToolResult) -> Any:
    assert not result.is_error, _text(result)
    assert result.structured_content is not None
    return result.structured_content


async def test_only_the_read_only_tools_are_exposed(
    app: FastAPI, client: httpx.AsyncClient, shared_trip: SharedTrip
) -> None:
    async with mcp_client(app, await _token(client, "viewer")) as mcp:
        tools = (await mcp.list_tools()).tools

    assert {tool.name for tool in tools} == READ_ONLY_TOOLS
    assert set(TRIP_TOOL_ARGUMENTS) == READ_ONLY_TOOLS - {"list_trips"}
    for tool in tools:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False


@pytest.mark.parametrize("username", ["organizer", "editor", "viewer"])
@pytest.mark.parametrize("tool", sorted(TRIP_TOOL_ARGUMENTS))
async def test_every_participant_can_use_trip_tools(
    app: FastAPI,
    client: httpx.AsyncClient,
    shared_trip: SharedTrip,
    fake: FakeTravelProvider,
    tool: str,
    username: str,
) -> None:
    async with mcp_client(app, await _token(client, username)) as mcp:
        result = await mcp.call_tool(tool, {"trip_id": shared_trip.id} | TRIP_TOOL_ARGUMENTS[tool])

    assert not result.is_error, _text(result)


@pytest.mark.parametrize("tool", sorted(TRIP_TOOL_ARGUMENTS))
async def test_a_nonparticipant_gets_the_same_error_as_for_an_unknown_trip(
    app: FastAPI,
    client: httpx.AsyncClient,
    shared_trip: SharedTrip,
    fake: FakeTravelProvider,
    tool: str,
) -> None:
    async with mcp_client(app, await _token(client, "outsider")) as mcp:
        hidden = await mcp.call_tool(tool, {"trip_id": shared_trip.id} | TRIP_TOOL_ARGUMENTS[tool])
        unknown = await mcp.call_tool(
            tool, {"trip_id": str(uuid.uuid4())} | TRIP_TOOL_ARGUMENTS[tool]
        )

    assert hidden.is_error and unknown.is_error
    assert _text(hidden) == _text(unknown)
    assert "Trip not found." in _text(hidden)
    # No provider call is spent on a trip the user cannot see.
    assert fake.queries == []


@pytest.mark.parametrize(
    ("username", "expected"), [("viewer", [TripRole.VIEWER]), ("outsider", [])]
)
async def test_list_trips_returns_only_the_users_trips(
    app: FastAPI,
    client: httpx.AsyncClient,
    shared_trip: SharedTrip,
    username: str,
    expected: list[TripRole],
) -> None:
    async with mcp_client(app, await _token(client, username)) as mcp:
        trips = _structured(await mcp.call_tool("list_trips"))["result"]

    assert [trip["id"] for trip in trips] == [shared_trip.id] * len(expected)
    assert [trip["role"] for trip in trips] == expected


async def _logged_out_token(client: httpx.AsyncClient) -> str:
    token = await _token(client, "viewer")
    response = await client.post("/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert response.is_success, response.text
    return token


@pytest.mark.parametrize("credentials", ["missing", "garbage", "logged_out"])
async def test_mcp_requires_a_valid_session(
    client: httpx.AsyncClient, shared_trip: SharedTrip, credentials: str
) -> None:
    headers = {"Accept": "application/json, text/event-stream"}
    if credentials == "garbage":
        headers["Authorization"] = "Bearer not-a-session"
    elif credentials == "logged_out":
        headers["Authorization"] = f"Bearer {await _logged_out_token(client)}"

    response = await client.post(
        "/mcp/",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers=headers,
    )

    assert response.status_code == 401
    assert response.json()["code"] == ErrorCode.NOT_AUTHENTICATED
    assert response.headers["WWW-Authenticate"] == "Bearer"


async def test_a_removed_member_is_refused_on_the_next_call(
    app: FastAPI, client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    async with mcp_client(app, await _token(client, "viewer")) as mcp:
        before = await mcp.call_tool("get_trip", {"trip_id": shared_trip.id})
        await db_session.execute(
            delete(TripMember).where(
                TripMember.trip_id == uuid.UUID(shared_trip.id),
                TripMember.user_id == uuid.UUID(shared_trip.user_ids["viewer"]),
            )
        )
        await db_session.commit()
        after = await mcp.call_tool("get_trip", {"trip_id": shared_trip.id})

    assert not before.is_error
    assert after.is_error
    assert "Trip not found." in _text(after)


async def test_get_trip_reports_quotes_as_estimates_with_their_validity(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    clock: FrozenClock,
) -> None:
    query = SearchQuery(
        category=Category.ACTIVITY,
        destination="Lisbon",
        starts_on=date(2030, 6, 11),
        ends_on=date(2030, 6, 11),
        travelers=3,
    )
    await insert_item(db_session, shared_trip.id, make_offer(query, price="420.50"), clock.now())
    clock.advance(timedelta(hours=1))

    async with mcp_client(app, await _token(client, "viewer")) as mcp:
        detail = _structured(await mcp.call_tool("get_trip", {"trip_id": shared_trip.id}))
        issues = _structured(
            await mcp.call_tool("get_itinerary_issues", {"trip_id": shared_trip.id})
        )

    assert detail["trip"]["id"] == shared_trip.id
    [item] = detail["itinerary"]["items"]
    assert item["price_basis"] == PriceBasis.EXPIRED_ESTIMATE
    assert item["offer"]["price"] == "420.50"
    assert detail["itinerary"]["budget"]["projected_total"] == "420.50"
    assert IssueCode.EXPIRED_QUOTE in [issue["code"] for issue in issues["result"]]


async def test_get_trip_with_a_booking_matches_its_published_output_schema(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    clock: FrozenClock,
) -> None:
    query = SearchQuery(
        category=Category.ACTIVITY,
        destination="Lisbon",
        starts_on=date(2030, 6, 11),
        ends_on=date(2030, 6, 11),
        travelers=3,
    )
    offer = make_offer(query, offer_id="booked", price="120.00")
    item_id = await insert_item(db_session, shared_trip.id, offer, clock.now())
    await insert_booking(
        db_session, shared_trip.id, item_id, offer, BookingStatus.CONFIRMED, clock.now()
    )

    # The official client validates structured content against the tool's output schema.
    async with mcp_client(app, await _token(client, "viewer")) as mcp:
        detail = _structured(await mcp.call_tool("get_trip", {"trip_id": shared_trip.id}))

    [booking] = detail["itinerary"]["items"][0]["bookings"]
    assert (booking["item_id"], booking["offer"]["id"]) == (item_id, "booked")


async def test_get_budget_matches_the_itinerary_and_shows_booked_and_quoted_prices(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    clock: FrozenClock,
) -> None:
    query = SearchQuery(
        category=Category.ACTIVITY,
        destination="Lisbon",
        starts_on=date(2030, 6, 11),
        ends_on=date(2030, 6, 11),
        travelers=3,
    )
    booked = make_offer(query, offer_id="booked", price="120.00")
    booked_id = await insert_item(db_session, shared_trip.id, booked, clock.now())
    await insert_booking(
        db_session,
        shared_trip.id,
        booked_id,
        replace(booked, price=Decimal("150.00")),
        BookingStatus.CONFIRMED,
        clock.now(),
    )
    # Over the 2500.00 budget of the shared trip.
    await insert_item(
        db_session, shared_trip.id, make_offer(query, offer_id="big", price="2400.00"), clock.now()
    )
    rest = (
        await client.get(
            f"/trips/{shared_trip.id}/items", headers=await auth_headers(client, "viewer")
        )
    ).json()

    async with mcp_client(app, await _token(client, "viewer")) as mcp:
        detail = _structured(await mcp.call_tool("get_budget", {"trip_id": shared_trip.id}))
        issues = _structured(
            await mcp.call_tool("get_itinerary_issues", {"trip_id": shared_trip.id})
        )

    assert detail["budget"] == rest["budget"]
    assert [(line["item_id"], line["price_basis"], line["price"]) for line in detail["lines"]] == [
        (item["id"], item["price_basis"], item["price"]) for item in rest["items"]
    ]
    line = next(line for line in detail["lines"] if line["item_id"] == booked_id)
    assert (line["price_basis"], line["price"], line["quoted_price"]) == (
        PriceBasis.CONFIRMED,
        "150.00",
        "120.00",
    )
    assert detail["budget"]["confirmed"] == "150.00"
    assert detail["budget"]["budget_remaining"] == "-50.00"
    assert IssueCode.BUDGET_EXCEEDED in [issue["code"] for issue in issues["result"]]


async def test_search_offers_reports_failed_and_partial_destinations(
    app: FastAPI, client: httpx.AsyncClient, shared_trip: SharedTrip, fake: FakeTravelProvider
) -> None:
    fake.errors["Lisbon"] = ProviderUnavailable("Search is temporarily down.", "req-1")
    fake.partial_destinations.add("Porto")

    async with mcp_client(app, await _token(client, "viewer")) as mcp:
        search = _structured(
            await mcp.call_tool(
                "search_offers", {"trip_id": shared_trip.id, "category": Category.ACCOMMODATION}
            )
        )

    groups = {group["destination"]: group for group in search["results"]}
    assert groups["Lisbon"]["status"] == SearchStatus.FAILED
    assert groups["Lisbon"]["error_message"] == "Search is temporarily down."
    assert groups["Porto"]["status"] == SearchStatus.PARTIAL
    assert groups["Porto"]["warnings"]
    assert groups["Porto"]["offers"][0]["valid_until"]


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"category": Category.TRANSPORT}, "Transport searches need an origin."),
        (
            {
                "category": Category.ACCOMMODATION,
                "starts_on": "2030-06-12",
                "ends_on": "2030-06-10",
            },
            "The end date must be on or after the start date.",
        ),
        ({"category": Category.ACCOMMODATION, "travelers": 0}, "travelers"),
    ],
)
async def test_invalid_search_input_is_a_readable_tool_error(
    app: FastAPI,
    client: httpx.AsyncClient,
    shared_trip: SharedTrip,
    fake: FakeTravelProvider,
    arguments: dict[str, Any],
    message: str,
) -> None:
    async with mcp_client(app, await _token(client, "viewer")) as mcp:
        result = await mcp.call_tool("search_offers", {"trip_id": shared_trip.id} | arguments)

    assert result.is_error
    assert message in _text(result)
    assert fake.queries == []


async def test_an_unexpected_failure_is_a_tool_error_not_an_empty_result(
    app: FastAPI,
    client: httpx.AsyncClient,
    shared_trip: SharedTrip,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(*_: object) -> None:
        raise RuntimeError("database exploded")

    monkeypatch.setattr(itinerary_queries, "get_itinerary", broken)

    async with mcp_client(app, await _token(client, "viewer")) as mcp:
        result = await mcp.call_tool("get_itinerary_issues", {"trip_id": shared_trip.id})

    assert result.is_error
    assert result.structured_content is None
    assert "get_itinerary_issues" in _text(result)
    # Internal details stay on the server.
    assert "database exploded" not in _text(result)
