"""The itinerary prices each item by its current booking and compares the exact totals with
the trip budget; booking changes and later provider prices never shift a booked price."""

import uuid
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.bookings.constants import BookingStatus
from app.bookings.models import Booking
from app.planning.itinerary import IssueCode, PriceBasis
from app.provider.interface import Category, Offer, SearchQuery
from app.trips.models import Trip
from tests.conftest import (
    FrozenClock,
    SharedTrip,
    auth_headers,
    insert_booking,
    insert_item,
    trip_state,
)
from tests.fake_provider import FakeTravelProvider, make_offer

_QUERY = SearchQuery(
    category=Category.ACTIVITY,
    destination="Lisbon",
    starts_on=date(2030, 6, 11),
    ends_on=date(2030, 6, 11),
    travelers=3,
)
SUBTOTALS = ("confirmed", "pending", "unknown", "estimate", "expired_estimate")


@pytest.fixture
async def editor(client: httpx.AsyncClient, shared_trip: SharedTrip) -> dict[str, str]:
    return await auth_headers(client, "editor")


@pytest.fixture
async def viewer(client: httpx.AsyncClient, shared_trip: SharedTrip) -> dict[str, str]:
    return await auth_headers(client, "viewer")


def _offer(offer_id: str, price: str) -> Offer:
    return make_offer(_QUERY, offer_id=offer_id, price=price)


async def _itinerary(
    client: httpx.AsyncClient, trip: SharedTrip, headers: dict[str, str]
) -> dict[str, Any]:
    response = await client.get(f"/trips/{trip.id}/items", headers=headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def _set_budget(db_session: AsyncSession, trip: SharedTrip, amount: str) -> None:
    await db_session.execute(
        update(Trip).where(Trip.id == uuid.UUID(trip.id)).values(budget_amount=Decimal(amount))
    )
    await db_session.commit()


def _budget_issues(body: dict[str, Any]) -> list[dict[str, Any]]:
    return [issue for issue in body["issues"] if issue["code"] == IssueCode.BUDGET_EXCEEDED]


async def test_totals_are_exact_sums_of_the_line_prices_as_strings(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    viewer: dict[str, str],
    clock: FrozenClock,
) -> None:
    await _set_budget(db_session, shared_trip, "2000000.00")
    for offer_id, price in [("a", "0.10"), ("b", "0.20"), ("c", "1234567.89")]:
        await insert_item(db_session, shared_trip.id, _offer(offer_id, price), clock.now())

    body = await _itinerary(client, shared_trip, viewer)

    assert "estimated_total" not in body
    assert body["budget"] == {
        "budget_amount": "2000000.00",
        "confirmed": "0.00",
        "pending": "0.00",
        "unknown": "0.00",
        "estimate": "1234568.19",
        "expired_estimate": "0.00",
        "outstanding_estimates": "1234568.19",
        "projected_total": "1234568.19",
        "budget_remaining": "765431.81",
        "projected_per_traveler": "411522.73",
        "currency": "USD",
    }
    assert sum(Decimal(item["price"]) for item in body["items"]) == Decimal("1234568.19")


@pytest.mark.parametrize(
    ("status", "basis", "subtotal"),
    [
        (BookingStatus.SUBMITTING, PriceBasis.PENDING, "pending"),
        (BookingStatus.PENDING, PriceBasis.PENDING, "pending"),
        (BookingStatus.CONFIRMED, PriceBasis.CONFIRMED, "confirmed"),
        (BookingStatus.UNKNOWN, PriceBasis.UNKNOWN, "unknown"),
        (BookingStatus.FAILED, PriceBasis.ESTIMATE, "estimate"),
        (BookingStatus.REJECTED, PriceBasis.ESTIMATE, "estimate"),
    ],
)
async def test_a_booking_status_change_moves_the_line_without_a_trip_version_bump(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    viewer: dict[str, str],
    clock: FrozenClock,
    status: BookingStatus,
    basis: PriceBasis,
    subtotal: str,
) -> None:
    quote = _offer("tour", "120.00")
    item_id = await insert_item(db_session, shared_trip.id, quote, clock.now())
    # The user accepted a changed price at review; the item keeps its earlier quote.
    booking_id = await insert_booking(
        db_session,
        shared_trip.id,
        item_id,
        replace(quote, price=Decimal("150.00")),
        BookingStatus.SUBMITTING,
        clock.now(),
    )
    version = (await trip_state(db_session, shared_trip.id)).version
    await db_session.execute(
        update(Booking).where(Booking.id == uuid.UUID(booking_id)).values(status=status)
    )
    await db_session.commit()

    body = await _itinerary(client, shared_trip, viewer)

    amount = "120.00" if basis == PriceBasis.ESTIMATE else "150.00"
    [item] = body["items"]
    assert (item["price_basis"], item["price"], item["offer"]["price"]) == (
        basis,
        amount,
        "120.00",
    )
    assert {name: body["budget"][name] for name in SUBTOTALS} == {
        name: amount if name == subtotal else "0.00" for name in SUBTOTALS
    }
    assert body["budget"]["projected_total"] == amount
    assert body["trip_version"] == version


async def test_a_confirmed_price_stays_put_when_the_provider_price_changes_and_the_quote_expires(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    clock: FrozenClock,
) -> None:
    quote = _offer("tour", "120.00")
    item_id = await insert_item(db_session, shared_trip.id, quote, clock.now())
    await insert_booking(
        db_session, shared_trip.id, item_id, quote, BookingStatus.CONFIRMED, clock.now()
    )
    fake = FakeTravelProvider()
    fake.offers["tour"] = replace(quote, price=Decimal("199.00"), revision="rev-2")
    app.state.travel_provider = fake
    review = await client.post(
        f"/trips/{shared_trip.id}/items/{item_id}/booking-review", headers=editor
    )
    clock.current = quote.valid_until + timedelta(minutes=1)

    body = await _itinerary(client, shared_trip, editor)

    assert review.status_code == 200, review.text
    [item] = body["items"]
    assert (item["price_basis"], item["price"]) == (PriceBasis.CONFIRMED, "120.00")
    assert body["budget"]["confirmed"] == body["budget"]["projected_total"] == "120.00"


async def test_an_expired_estimate_keeps_counting_in_the_projected_total(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    viewer: dict[str, str],
    clock: FrozenClock,
) -> None:
    quote = _offer("tour", "300.00")
    await insert_item(db_session, shared_trip.id, quote, clock.now())
    before = await _itinerary(client, shared_trip, viewer)
    clock.current = quote.valid_until

    after = await _itinerary(client, shared_trip, viewer)

    assert before["budget"]["estimate"] == after["budget"]["expired_estimate"] == "300.00"
    assert after["budget"]["estimate"] == "0.00"
    assert after["budget"]["projected_total"] == before["budget"]["projected_total"]


@pytest.mark.parametrize(
    ("budget", "prices", "remaining", "exceeded"),
    [
        ("0.00", [], "0.00", False),
        ("500.00", ["200.00", "300.00"], "0.00", False),
        ("499.99", ["200.00", "300.00"], "-0.01", True),
        ("0.00", ["250.00"], "-250.00", True),
    ],
)
async def test_the_budget_is_exceeded_only_when_the_projected_total_is_above_it(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    viewer: dict[str, str],
    clock: FrozenClock,
    budget: str,
    prices: list[str],
    remaining: str,
    exceeded: bool,
) -> None:
    await _set_budget(db_session, shared_trip, budget)
    for index, price in enumerate(prices):
        await insert_item(db_session, shared_trip.id, _offer(f"o{index}", price), clock.now())

    body = await _itinerary(client, shared_trip, viewer)

    assert body["budget"]["budget_remaining"] == remaining
    issues = _budget_issues(body)
    assert len(issues) == (1 if exceeded else 0)
    if exceeded:
        assert issues[0]["item_ids"] == issues[0]["dates"] == []
        assert f"USD {body['budget']['projected_total']}" in issues[0]["message"]


async def test_adding_the_item_that_crosses_the_budget_reports_it_in_the_write_response(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
) -> None:
    await _set_budget(db_session, shared_trip, "100.00")
    fake = FakeTravelProvider()
    fake.offers["tour"] = _offer("tour", "100.01")
    app.state.travel_provider = fake
    version = (await trip_state(db_session, shared_trip.id)).version

    response = await client.post(
        f"/trips/{shared_trip.id}/items",
        json={"offer_id": "tour", "expected_version": version},
        headers=editor,
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["budget"]["budget_remaining"] == "-0.01"
    assert len(_budget_issues(body)) == 1


async def test_a_removed_item_no_longer_counts(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    clock: FrozenClock,
) -> None:
    kept = _offer("kept", "80.00")
    removed = _offer("removed", "900.00")
    await insert_item(db_session, shared_trip.id, kept, clock.now())
    removed_id = await insert_item(db_session, shared_trip.id, removed, clock.now())
    await insert_booking(
        db_session, shared_trip.id, removed_id, removed, BookingStatus.REJECTED, clock.now()
    )
    version = (await trip_state(db_session, shared_trip.id)).version

    response = await client.delete(
        f"/trips/{shared_trip.id}/items/{removed_id}",
        params={"expected_version": version},
        headers=editor,
    )

    assert response.status_code == 200, response.text
    budget = response.json()["budget"]
    assert budget["projected_total"] == budget["estimate"] == "80.00"
