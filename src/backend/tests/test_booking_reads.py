"""Booking reads: the trip's booking history with the accepted terms, each item's bookings in
the itinerary with the price basis of its current booking, scoped to the authorized trip."""

import uuid
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.bookings.constants import BookingStatus
from app.bookings.models import Booking
from app.core.errors import ErrorCode
from app.planning.itinerary import PriceBasis
from app.provider.factory import get_travel_provider
from app.provider.interface import Category, SearchQuery
from tests.conftest import (
    FrozenClock,
    SharedTrip,
    auth_headers,
    insert_booking,
    insert_item,
    trip_payload,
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
TOUR = make_offer(_QUERY, offer_id="tour", price="420.00")
CRUISE = make_offer(_QUERY, offer_id="cruise", price="150.00")


@pytest.fixture
def fake(app: FastAPI) -> FakeTravelProvider:
    provider = FakeTravelProvider(offers={TOUR.id: TOUR, CRUISE.id: CRUISE})
    app.dependency_overrides[get_travel_provider] = lambda: provider
    return provider


@pytest.fixture
async def viewer(client: httpx.AsyncClient, shared_trip: SharedTrip) -> dict[str, str]:
    return await auth_headers(client, "viewer")


async def _set_failure(db_session: AsyncSession, booking_id: str, code: str, message: str) -> None:
    await db_session.execute(
        update(Booking)
        .where(Booking.id == uuid.UUID(booking_id))
        .values(failure_code=code, failure_message=message)
    )
    await db_session.commit()


async def test_the_history_lists_every_booking_newest_first_with_its_accepted_terms(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    viewer: dict[str, str],
    fake: FakeTravelProvider,
    clock: FrozenClock,
) -> None:
    tour_item = await insert_item(db_session, shared_trip.id, TOUR, clock.now())
    cruise_item = await insert_item(db_session, shared_trip.id, CRUISE, clock.now())
    failed = await insert_booking(
        db_session, shared_trip.id, cruise_item, CRUISE, BookingStatus.FAILED, clock.now()
    )
    await _set_failure(db_session, failed, "SUPPLIER_DECLINED", "The supplier declined.")
    confirmed = await insert_booking(
        db_session,
        shared_trip.id,
        tour_item,
        TOUR,
        BookingStatus.CONFIRMED,
        clock.now() + timedelta(minutes=1),
    )
    # The failed booking's item is removed; its booking stays in the history.
    version = (await trip_state(db_session, shared_trip.id)).version
    removed = await client.delete(
        f"/trips/{shared_trip.id}/items/{cruise_item}",
        params={"expected_version": version},
        headers=await auth_headers(client, "editor"),
    )
    assert removed.status_code == 200, removed.text
    # The provider's price moved after confirmation; reads show what was accepted.
    fake.offers[TOUR.id] = replace(TOUR, price=Decimal("999.00"), revision="rev-9")

    response = await client.get(f"/trips/{shared_trip.id}/bookings", headers=viewer)

    assert response.status_code == 200, response.text
    body = response.json()
    assert [booking["id"] for booking in body] == [confirmed, failed]
    newest, oldest = body
    assert newest["item_id"] == tour_item
    assert newest["status"] == BookingStatus.CONFIRMED
    assert newest["accepted_price"] == "420.00"
    assert newest["offer"]["price"] == "420.00"
    assert newest["accepted_revision"] == "rev-1"
    assert oldest["item_id"] is None
    assert oldest["status"] == BookingStatus.FAILED
    assert oldest["failure_code"] == "SUPPLIER_DECLINED"
    assert oldest["failure_message"] == "The supplier declined."
    assert oldest["offer"]["id"] == CRUISE.id
    for booking in body:
        assert not {"client_reference", "idempotency_key", "correlation_id"} & booking.keys()
    assert fake.offer_requests == []

    one = await client.get(f"/trips/{shared_trip.id}/bookings/{failed}", headers=viewer)

    assert one.status_code == 200, one.text
    assert one.json() == oldest


async def test_a_booking_of_another_trip_is_not_found(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    clock: FrozenClock,
) -> None:
    organizer = await auth_headers(client, "organizer")
    other = await client.post("/trips", json=trip_payload(name="Other"), headers=organizer)
    assert other.status_code == 201, other.text
    other_trip = other.json()["id"]
    other_item = await insert_item(db_session, other_trip, TOUR, clock.now())
    other_booking = await insert_booking(
        db_session, other_trip, other_item, TOUR, BookingStatus.CONFIRMED, clock.now()
    )

    # The organizer belongs to both trips; the booking is only found through its own.
    foreign = await client.get(
        f"/trips/{shared_trip.id}/bookings/{other_booking}", headers=organizer
    )
    unknown = await client.get(
        f"/trips/{shared_trip.id}/bookings/{uuid.uuid4()}", headers=organizer
    )
    listed = await client.get(f"/trips/{shared_trip.id}/bookings", headers=organizer)
    own = await client.get(f"/trips/{other_trip}/bookings/{other_booking}", headers=organizer)

    assert foreign.status_code == unknown.status_code == 404
    assert foreign.json()["code"] == unknown.json()["code"] == ErrorCode.BOOKING_NOT_FOUND
    assert listed.json() == []
    assert own.status_code == 200


async def test_the_itinerary_embeds_each_items_bookings_and_prices_by_the_current_one(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    viewer: dict[str, str],
    clock: FrozenClock,
) -> None:
    tour_item = await insert_item(db_session, shared_trip.id, TOUR, clock.now())
    cruise_item = await insert_item(db_session, shared_trip.id, CRUISE, clock.now())
    before = (await client.get(f"/trips/{shared_trip.id}/items", headers=viewer)).json()
    # The tour failed once and was booked again; the cruise failed and was left alone.
    first_try = await insert_booking(
        db_session, shared_trip.id, tour_item, TOUR, BookingStatus.FAILED, clock.now()
    )
    second_try = await insert_booking(
        db_session,
        shared_trip.id,
        tour_item,
        TOUR,
        BookingStatus.CONFIRMED,
        clock.now() + timedelta(minutes=1),
    )
    cruise_failed = await insert_booking(
        db_session, shared_trip.id, cruise_item, CRUISE, BookingStatus.FAILED, clock.now()
    )

    response = await client.get(f"/trips/{shared_trip.id}/items", headers=viewer)

    assert response.status_code == 200, response.text
    body = response.json()
    items = {item["id"]: item for item in body["items"]}
    tour, cruise = items[tour_item], items[cruise_item]
    assert [booking["id"] for booking in tour["bookings"]] == [second_try, first_try]
    assert tour["bookings"][0]["status"] == BookingStatus.CONFIRMED
    assert tour["price_basis"] == PriceBasis.CONFIRMED
    assert [booking["id"] for booking in cruise["bookings"]] == [cruise_failed]
    assert cruise["price_basis"] == PriceBasis.ESTIMATE
    assert {item["id"]: item["bookings"] for item in before["items"]} == {
        tour_item: [],
        cruise_item: [],
    }
    assert tour["price"] == "420.00"
    assert cruise["price"] == "150.00"
    assert body["budget"]["confirmed"] == "420.00"
    assert body["budget"]["estimate"] == "150.00"
    assert body["budget"]["projected_total"] == before["budget"]["projected_total"] == "570.00"
    assert body["issues"] == before["issues"]


@pytest.mark.parametrize(
    ("status", "basis"),
    [
        (BookingStatus.SUBMITTING, PriceBasis.PENDING),
        (BookingStatus.PENDING, PriceBasis.PENDING),
        (BookingStatus.UNKNOWN, PriceBasis.UNKNOWN),
        (BookingStatus.REJECTED, PriceBasis.EXPIRED_ESTIMATE),
    ],
)
async def test_the_price_basis_follows_the_current_bookings_status(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    viewer: dict[str, str],
    clock: FrozenClock,
    status: BookingStatus,
    basis: PriceBasis,
) -> None:
    item_id = await insert_item(db_session, shared_trip.id, TOUR, clock.now())
    await insert_booking(db_session, shared_trip.id, item_id, TOUR, status, clock.now())
    # Past the quote's validity: only a booking that may exist keeps the accepted price.
    clock.advance(timedelta(minutes=20))

    response = await client.get(f"/trips/{shared_trip.id}/items", headers=viewer)

    [item] = response.json()["items"]
    assert item["price_basis"] == basis
