"""An item whose booking may exist, or exists, at the provider cannot be removed, and a removal
racing a booking request for the same item never lets both succeed."""

import asyncio
import uuid
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bookings import queries as bookings_queries
from app.bookings import service as bookings_service
from app.bookings.constants import ACTIVE_STATUSES, BookingStatus
from app.bookings.models import Booking
from app.core.errors import ErrorCode
from app.itinerary import service as itinerary_service
from app.provider.factory import get_travel_provider
from app.provider.interface import Category, SearchQuery
from app.trips import service as trips_service
from app.trips.constants import TripEventKind
from tests.conftest import (
    FrozenClock,
    SharedTrip,
    auth_headers,
    insert_booking,
    insert_item,
    row_counts,
    trip_state,
    wait_until_blocked,
)
from tests.fake_provider import FakeTravelProvider, make_offer

# Upper bound for waits on events that the code under test must set; never a synchronizing sleep.
WAIT = 5

_QUERY = SearchQuery(
    category=Category.ACTIVITY,
    destination="Lisbon",
    starts_on=date(2030, 6, 11),
    ends_on=date(2030, 6, 11),
    travelers=3,
)
OFFER = make_offer(_QUERY, offer_id="tour")


@pytest.fixture
def fake(app: FastAPI) -> FakeTravelProvider:
    provider = FakeTravelProvider(offers={OFFER.id: OFFER})
    app.dependency_overrides[get_travel_provider] = lambda: provider
    return provider


@pytest.fixture
async def editor(client: httpx.AsyncClient, shared_trip: SharedTrip) -> dict[str, str]:
    return await auth_headers(client, "editor")


@pytest.fixture
async def item_id(db_session: AsyncSession, shared_trip: SharedTrip, clock: FrozenClock) -> str:
    return await insert_item(db_session, shared_trip.id, OFFER, clock.now())


async def _remove(
    client: httpx.AsyncClient, trip_id: str, item_id: str, headers: dict[str, str], version: int
) -> httpx.Response:
    return await client.delete(
        f"/trips/{trip_id}/items/{item_id}",
        params={"expected_version": version},
        headers=headers,
    )


def _booking_body(item_id: str) -> dict[str, Any]:
    return {
        "intent_id": str(uuid.uuid4()),
        "item_id": item_id,
        "offer_id": OFFER.id,
        "revision": OFFER.revision,
        "price": str(OFFER.price),
    }


async def _bookings(app: FastAPI) -> list[Booking]:
    async with app.state.sessionmaker() as fresh:
        return list(await fresh.scalars(select(Booking)))


@pytest.mark.parametrize("status", sorted(ACTIVE_STATUSES))
async def test_an_item_with_an_active_booking_cannot_be_removed(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    item_id: str,
    clock: FrozenClock,
    status: BookingStatus,
) -> None:
    # An earlier failed attempt does not unblock a later active one.
    await insert_booking(
        db_session, shared_trip.id, item_id, OFFER, BookingStatus.FAILED, clock.now()
    )
    await insert_booking(
        db_session, shared_trip.id, item_id, OFFER, status, clock.now() + timedelta(minutes=1)
    )
    before = await trip_state(db_session, shared_trip.id)

    response = await _remove(client, shared_trip.id, item_id, editor, before.version)

    assert response.status_code == 409, response.text
    assert response.json()["code"] == ErrorCode.ITEM_HAS_ACTIVE_BOOKING
    after = await trip_state(db_session, shared_trip.id)
    assert after == before
    assert after.items == [OFFER.id]
    assert TripEventKind.ITEM_REMOVED not in [kind for kind, _, _ in after.events]


async def test_an_item_whose_bookings_all_ended_without_one_is_removed_and_its_history_kept(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    item_id: str,
    clock: FrozenClock,
) -> None:
    failed = await insert_booking(
        db_session, shared_trip.id, item_id, OFFER, BookingStatus.FAILED, clock.now()
    )
    rejected = await insert_booking(
        db_session, shared_trip.id, item_id, OFFER, BookingStatus.REJECTED, clock.now()
    )
    before = await trip_state(db_session, shared_trip.id)

    response = await _remove(client, shared_trip.id, item_id, editor, before.version)

    assert response.status_code == 200, response.text
    assert response.json()["items"] == []
    after = await trip_state(db_session, shared_trip.id)
    assert after.items == []
    assert after.version == before.version + 1
    assert after.events[-1][0] == TripEventKind.ITEM_REMOVED
    bookings = {str(booking.id): booking for booking in await _bookings(app)}
    assert bookings.keys() == {failed, rejected}
    assert all(booking.itinerary_item_id is None for booking in bookings.values())


async def test_a_removal_holding_the_item_makes_a_racing_booking_request_find_no_item(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    item_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    locked, release = asyncio.Event(), asyncio.Event()
    check_bookings = bookings_queries.has_active_booking

    async def hold_after_locking(session: AsyncSession, item: uuid.UUID) -> bool:
        locked.set()
        await release.wait()
        return await check_bookings(session, item)

    monkeypatch.setattr(itinerary_service, "has_active_booking", hold_after_locking)
    version = (await trip_state(db_session, shared_trip.id)).version

    removal = asyncio.create_task(_remove(client, shared_trip.id, item_id, editor, version))
    await asyncio.wait_for(locked.wait(), WAIT)
    request = asyncio.create_task(
        client.post(
            f"/trips/{shared_trip.id}/bookings", json=_booking_body(item_id), headers=editor
        )
    )
    # The booking request has passed its checks and waits on the item the removal holds.
    await wait_until_blocked(db_session, 1)
    release.set()
    removed, requested = await asyncio.gather(removal, request)

    assert removed.status_code == 200, removed.text
    assert requested.status_code == 404, requested.text
    assert requested.json()["code"] == ErrorCode.ITEM_NOT_FOUND
    assert fake.offer_requests == [OFFER.id]
    counts = await row_counts(app)
    assert (counts.bookings, counts.jobs) == (0, 0)
    assert (await trip_state(db_session, shared_trip.id)).items == []


async def test_a_booking_request_holding_the_item_makes_a_racing_removal_conflict(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    item_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    locked, release = asyncio.Event(), asyncio.Event()
    record_event = trips_service.record_trip_event

    async def hold_after_inserting(session: AsyncSession, **kwargs: Any) -> None:
        locked.set()
        await release.wait()
        await record_event(session, **kwargs)

    monkeypatch.setattr(bookings_service, "record_trip_event", hold_after_inserting)
    before = await trip_state(db_session, shared_trip.id)

    request = asyncio.create_task(
        client.post(
            f"/trips/{shared_trip.id}/bookings", json=_booking_body(item_id), headers=editor
        )
    )
    await asyncio.wait_for(locked.wait(), WAIT)
    removal = asyncio.create_task(_remove(client, shared_trip.id, item_id, editor, before.version))
    # The removal has bumped its version and waits on the item the request holds.
    await wait_until_blocked(db_session, 1)
    release.set()
    requested, removed = await asyncio.gather(request, removal)

    assert requested.status_code == 202, requested.text
    assert removed.status_code == 409, removed.text
    assert removed.json()["code"] == ErrorCode.ITEM_HAS_ACTIVE_BOOKING
    [booking] = await _bookings(app)
    assert str(booking.itinerary_item_id) == item_id
    assert booking.status == BookingStatus.SUBMITTING
    after = await trip_state(db_session, shared_trip.id)
    assert after.items == [OFFER.id]
    assert after.version == before.version
    assert TripEventKind.ITEM_REMOVED not in [kind for kind, _, _ in after.events]
