"""Booking review: the offer's live terms are compared with the item's quote, a change asks
for explicit acceptance, an option that cannot be booked says so, and nothing is written."""

import uuid
from dataclasses import replace
from datetime import date, timedelta, timezone
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bookings.constants import ACTIVE_STATUSES, BookingStatus, ReviewField
from app.core.errors import ErrorCode
from app.itinerary.models import ItineraryItem
from app.provider.factory import get_travel_provider
from app.provider.interface import Category, ProviderUnavailable, SearchQuery
from tests.conftest import (
    PROVIDER_TEST_BASE_URL,
    PROVIDER_TOKEN,
    FrozenClock,
    MockControl,
    SharedTrip,
    auth_headers,
    insert_booking,
    insert_item,
    row_counts,
    trip_payload,
    trip_state,
)
from tests.fake_provider import FAKE_REQUEST_ID, FakeTravelProvider, make_offer

ATACAMA = "San Pedro de Atacama"
FLAKY_PRICE_TEMPLATE = "altiplano-atacama-adobe"
PLAIN_TEMPLATE = "altiplano-atacama-hostel"

OFFER = make_offer(
    SearchQuery(
        category=Category.ACTIVITY,
        destination="Lisbon",
        starts_on=date(2030, 6, 11),
        ends_on=date(2030, 6, 11),
        travelers=3,
    ),
    offer_id="tour",
)


@pytest.fixture
def fake(app: FastAPI) -> FakeTravelProvider:
    provider = FakeTravelProvider(offers={OFFER.id: OFFER})
    app.dependency_overrides[get_travel_provider] = lambda: provider
    return provider


@pytest.fixture
async def editor(client: httpx.AsyncClient, shared_trip: SharedTrip) -> dict[str, str]:
    return await auth_headers(client, "editor")


async def _review(
    client: httpx.AsyncClient, trip_id: str, item_id: str, headers: dict[str, str]
) -> httpx.Response:
    return await client.post(f"/trips/{trip_id}/items/{item_id}/booking-review", headers=headers)


def _changes(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {change["field"]: change for change in body["changes"]}


async def test_unchanged_terms_can_be_booked_without_new_acceptance(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    clock: FrozenClock,
) -> None:
    item_id = await insert_item(db_session, shared_trip.id, OFFER, clock.now())

    response = await _review(client, shared_trip.id, item_id, editor)

    assert response.status_code == 200, response.text
    body = response.json()
    assert fake.offer_requests == [OFFER.id]
    assert body["item_id"] == item_id
    assert body["changes"] == []
    assert body["requires_acceptance"] is False
    assert body["can_book"] is True
    assert body["offer"]["price"] == "420.00"
    assert body["offer"]["revision"] == OFFER.revision
    assert body["quoted"]["price"] == "420.00"
    assert body["reviewed_at"] == clock.now().isoformat().replace("+00:00", "Z")


async def test_a_schedule_change_is_compared_as_instants(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    clock: FrozenClock,
) -> None:
    item_id = await insert_item(db_session, shared_trip.id, OFFER, clock.now())
    # The same instants written with another offset are not a change.
    lisbon = timezone(timedelta(hours=1))
    fake.offers[OFFER.id] = replace(
        OFFER,
        starts_at=OFFER.starts_at.astimezone(lisbon),
        ends_at=OFFER.ends_at.astimezone(lisbon),
    )
    assert (await _review(client, shared_trip.id, item_id, editor)).json()["changes"] == []

    fake.offers[OFFER.id] = replace(OFFER, starts_at=OFFER.starts_at + timedelta(hours=1))
    body = (await _review(client, shared_trip.id, item_id, editor)).json()

    assert _changes(body)[ReviewField.SCHEDULE]["current"]["starts_at"] == (
        (OFFER.starts_at + timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    )
    assert body["requires_acceptance"] is True


@pytest.mark.parametrize("status", sorted(ACTIVE_STATUSES))
async def test_an_item_with_an_active_booking_cannot_be_booked_again(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    clock: FrozenClock,
    app: FastAPI,
    status: BookingStatus,
) -> None:
    item_id = await insert_item(db_session, shared_trip.id, OFFER, clock.now())
    await insert_booking(db_session, shared_trip.id, item_id, OFFER, status, clock.now())
    before = await row_counts(app)

    body = (await _review(client, shared_trip.id, item_id, editor)).json()

    assert body["changes"] == []
    assert body["can_book"] is False
    assert await row_counts(app) == before


@pytest.mark.parametrize("status", [BookingStatus.FAILED, BookingStatus.REJECTED])
async def test_a_settled_unsuccessful_booking_does_not_block_a_new_one(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    clock: FrozenClock,
    status: BookingStatus,
) -> None:
    item_id = await insert_item(db_session, shared_trip.id, OFFER, clock.now())
    await insert_booking(db_session, shared_trip.id, item_id, OFFER, status, clock.now())

    body = (await _review(client, shared_trip.id, item_id, editor)).json()

    assert body["can_book"] is True


async def test_an_item_of_another_trip_is_not_found(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    clock: FrozenClock,
) -> None:
    organizer = await auth_headers(client, "organizer")
    other = await client.post("/trips", json=trip_payload(name="Other"), headers=organizer)
    other_item = await insert_item(db_session, other.json()["id"], OFFER, clock.now())

    # The organizer belongs to both trips; the item is still not part of this one.
    response = await _review(client, shared_trip.id, other_item, organizer)
    unknown = await _review(client, shared_trip.id, str(uuid.uuid4()), editor)

    assert response.status_code == unknown.status_code == 404
    assert response.json()["code"] == unknown.json()["code"] == ErrorCode.ITEM_NOT_FOUND
    assert fake.offer_requests == []


async def test_a_provider_outage_is_reported_with_its_request_id_and_retry_after(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    clock: FrozenClock,
) -> None:
    item_id = await insert_item(db_session, shared_trip.id, OFFER, clock.now())
    fake.offer_errors[OFFER.id] = ProviderUnavailable("down", FAKE_REQUEST_ID, retry_after=9)

    response = await _review(client, shared_trip.id, item_id, editor)

    assert response.status_code == 503
    assert response.json()["code"] == ErrorCode.PROVIDER_UNAVAILABLE
    assert response.json()["details"] == {"provider_request_id": FAKE_REQUEST_ID}
    assert response.headers["Retry-After"] == "9"


# --- Against the real provider mock -------------------------------------------------------


@pytest.fixture
async def organizer(demo_users: None, client: httpx.AsyncClient) -> dict[str, str]:
    return await auth_headers(client, "organizer")


@pytest.fixture
async def atacama_trip(client: httpx.AsyncClient, organizer: dict[str, str]) -> str:
    response = await client.post(
        "/trips",
        json=trip_payload(
            destinations=[ATACAMA], starts_on="2031-01-10", ends_on="2031-01-14", travelers=3
        ),
        headers=organizer,
    )
    assert response.status_code == 201, response.text
    trip_id: str = response.json()["id"]
    return trip_id


async def _added_mock_offer(
    client: httpx.AsyncClient, trip_id: str, headers: dict[str, str], template: str
) -> tuple[str, str]:
    """Searches the mock directly, then adds the template's offer through the API, which
    is the offer's first quote retrieval. Returns the offer and item ids."""
    async with httpx.AsyncClient(
        base_url=f"{PROVIDER_TEST_BASE_URL}/v1",
        headers={"Authorization": f"Bearer {PROVIDER_TOKEN}"},
    ) as raw:
        search = await raw.post(
            "/offers/search",
            json={
                "category": "accommodation",
                "destination": ATACAMA,
                "startsOn": "2031-01-10",
                "endsOn": "2031-01-14",
                "travelers": 3,
            },
        )
    assert search.status_code == 200, search.text
    [offer_id] = [o["id"] for o in search.json()["offers"] if o["id"].startswith(template + "-")]
    added = await client.post(
        f"/trips/{trip_id}/items",
        json={"offer_id": offer_id, "expected_version": 1},
        headers=headers,
    )
    assert added.status_code == 201, added.text
    [item] = added.json()["items"]
    return offer_id, item["id"]


async def test_a_changed_price_requires_acceptance_and_leaves_the_quote_untouched(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    app: FastAPI,
    atacama_trip: str,
    organizer: dict[str, str],
    mock_control: MockControl,
) -> None:
    _, item_id = await _added_mock_offer(client, atacama_trip, organizer, FLAKY_PRICE_TEMPLATE)
    quoted_price = await db_session.scalar(
        select(ItineraryItem.quoted_price).where(ItineraryItem.id == uuid.UUID(item_id))
    )
    before = await row_counts(app)

    # The second quote retrieval of this offer raises its price.
    response = await _review(client, atacama_trip, item_id, organizer)

    assert response.status_code == 200, response.text
    body = response.json()
    changes = _changes(body)
    assert set(changes) == {ReviewField.PRICE, ReviewField.REVISION}
    assert quoted_price is not None
    assert changes[ReviewField.PRICE]["previous"] == str(quoted_price)
    assert changes[ReviewField.PRICE]["current"] == body["offer"]["price"]
    assert Decimal(body["offer"]["price"]) == (quoted_price * Decimal("1.08")).quantize(
        Decimal("0.01")
    )
    assert changes[ReviewField.REVISION]["previous"] == body["quoted"]["revision"]
    assert changes[ReviewField.REVISION]["current"] == body["offer"]["revision"]
    assert body["requires_acceptance"] is True
    assert body["can_book"] is True
    stored = await db_session.scalar(
        select(ItineraryItem.quoted_price)
        .where(ItineraryItem.id == uuid.UUID(item_id))
        .execution_options(populate_existing=True)
    )
    assert stored == quoted_price
    assert (await trip_state(db_session, atacama_trip)).version == 2
    assert await row_counts(app) == before


async def test_an_unavailable_offer_cannot_be_booked(
    client: httpx.AsyncClient,
    app: FastAPI,
    atacama_trip: str,
    organizer: dict[str, str],
    mock_control: MockControl,
) -> None:
    offer_id, item_id = await _added_mock_offer(client, atacama_trip, organizer, PLAIN_TEMPLATE)
    await mock_control.call("POST", f"offers/{offer_id}", {"available": False})
    before = await row_counts(app)

    body = (await _review(client, atacama_trip, item_id, organizer)).json()

    assert body["can_book"] is False
    changes = _changes(body)
    assert changes[ReviewField.AVAILABILITY] == {
        "field": ReviewField.AVAILABILITY,
        "previous": True,
        "current": False,
    }
    assert body["requires_acceptance"] is True
    assert await row_counts(app) == before


async def test_a_provider_outage_is_a_503_with_the_providers_request_id(
    client: httpx.AsyncClient,
    app: FastAPI,
    atacama_trip: str,
    organizer: dict[str, str],
    mock_control: MockControl,
) -> None:
    _, item_id = await _added_mock_offer(client, atacama_trip, organizer, PLAIN_TEMPLATE)
    await mock_control.call("POST", "failure", {"mode": "unavailable"})
    before = await row_counts(app)

    response = await _review(client, atacama_trip, item_id, organizer)

    assert response.status_code == 503, response.text
    assert response.json()["code"] == ErrorCode.PROVIDER_UNAVAILABLE
    assert response.json()["details"]["provider_request_id"]
    assert await row_counts(app) == before


async def test_an_offer_the_provider_no_longer_knows_is_not_found(
    client: httpx.AsyncClient,
    app: FastAPI,
    atacama_trip: str,
    organizer: dict[str, str],
    mock_control: MockControl,
) -> None:
    _, item_id = await _added_mock_offer(client, atacama_trip, organizer, PLAIN_TEMPLATE)
    # Forgets every offer, so the item's offer id is unknown to the provider.
    await mock_control.reset()
    before = await row_counts(app)

    response = await _review(client, atacama_trip, item_id, organizer)

    assert response.status_code == 404, response.text
    assert response.json()["code"] == ErrorCode.OFFER_NOT_FOUND
    assert await row_counts(app) == before
