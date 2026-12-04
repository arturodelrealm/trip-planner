"""Itinerary writes: the provider sets every stored term, each write is versioned and logged
in one transaction, refused writes leave the trip untouched, and items read back as saved."""

import asyncio
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ErrorCode
from app.planning.itinerary import IssueCode, PriceBasis
from app.provider.factory import get_travel_provider
from app.provider.interface import (
    Category,
    Offer,
    ProviderRateLimited,
    ProviderTimeout,
    SearchQuery,
)
from app.trips.constants import TripEventKind
from tests.conftest import FrozenClock, SharedTrip, auth_headers, insert_item, trip_state
from tests.fake_provider import FakeTravelProvider, make_offer

SANTIAGO = timezone(timedelta(hours=-4))


def _offer(offer_id: str, category: Category = Category.ACTIVITY, **changes: object) -> Offer:
    query = SearchQuery(
        category=category,
        destination="Lisbon",
        starts_on=date(2030, 6, 11),
        ends_on=date(2030, 6, 11),
        travelers=3,
    )
    return replace(make_offer(query, offer_id=offer_id), **changes)  # type: ignore[arg-type]


@pytest.fixture
def fake(app: FastAPI) -> FakeTravelProvider:
    provider = FakeTravelProvider()
    app.dependency_overrides[get_travel_provider] = lambda: provider
    return provider


@pytest.fixture
async def editor(client: httpx.AsyncClient, shared_trip: SharedTrip) -> dict[str, str]:
    return await auth_headers(client, "editor")


def _items_url(trip: SharedTrip) -> str:
    return f"/trips/{trip.id}/items"


async def _add(
    client: httpx.AsyncClient,
    trip: SharedTrip,
    headers: dict[str, str],
    offer_id: str,
    version: int,
) -> httpx.Response:
    return await client.post(
        _items_url(trip), json={"offer_id": offer_id, "expected_version": version}, headers=headers
    )


async def test_adding_stores_the_providers_current_terms_not_what_the_client_saw(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    clock: FrozenClock,
) -> None:
    # The search showed 420.00; the provider quotes 455.50 by the time it is added.
    fake.offers["hotel"] = _offer(
        "hotel", Category.ACCOMMODATION, price=Decimal("455.50"), revision="rev-2"
    )

    response = await _add(client, shared_trip, editor, "hotel", 1)

    assert response.status_code == 201, response.text
    body = response.json()
    assert fake.offer_requests == ["hotel"]
    assert body["trip_version"] == 2
    [item] = body["items"]
    assert item["offer"]["id"] == "hotel"
    assert item["offer"]["price"] == "455.50"
    assert item["offer"]["revision"] == "rev-2"
    assert item["price_basis"] == PriceBasis.ESTIMATE
    assert item["quoted_at"] == clock.now().isoformat().replace("+00:00", "Z")
    assert item["price"] == "455.50"
    assert body["budget"]["estimate"] == body["budget"]["projected_total"] == "455.50"
    state = await trip_state(db_session, shared_trip.id)
    assert state.version == 2
    assert state.items == ["hotel"]
    kind, version, payload = state.events[-1]
    assert (kind, version) == (TripEventKind.ITEM_ADDED, 2)
    assert payload == {
        "item_id": item["id"],
        "offer_id": "hotel",
        "title": "Fake option",
        "category": "accommodation",
        "price": "455.50",
    }
    # Reopening the trip shows the same itinerary.
    reopened = await client.get(_items_url(shared_trip), headers=editor)
    assert reopened.json() == body


async def test_a_client_supplied_price_is_refused(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
) -> None:
    fake.offers["hotel"] = _offer("hotel")
    before = await trip_state(db_session, shared_trip.id)

    response = await client.post(
        _items_url(shared_trip),
        json={"offer_id": "hotel", "expected_version": 1, "price": "1.00"},
        headers=editor,
    )

    assert response.status_code == 422
    assert await trip_state(db_session, shared_trip.id) == before


async def test_schedules_keep_the_providers_local_offset(
    client: httpx.AsyncClient,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
) -> None:
    fake.offers["tour"] = _offer(
        "tour",
        starts_at=datetime(2030, 6, 11, 21, 0, tzinfo=SANTIAGO),
        ends_at=datetime(2030, 6, 11, 23, 30, tzinfo=SANTIAGO),
    )

    response = await _add(client, shared_trip, editor, "tour", 1)

    offer = response.json()["items"][0]["offer"]
    assert offer["starts_at"] == "2030-06-11T21:00:00-04:00"
    assert offer["ends_at"] == "2030-06-11T23:30:00-04:00"


@pytest.mark.parametrize(
    ("arrange", "status", "code"),
    [
        (
            lambda fake: fake.offers.update(gone=_offer("gone", available=False)),
            409,
            ErrorCode.OFFER_UNAVAILABLE,
        ),
        (lambda fake: None, 404, ErrorCode.OFFER_NOT_FOUND),
        (
            lambda fake: fake.offer_errors.update(gone=ProviderTimeout("Slow.", "req-9")),
            503,
            ErrorCode.PROVIDER_UNAVAILABLE,
        ),
    ],
    ids=["unavailable", "unknown", "provider-timeout"],
)
async def test_an_offer_that_cannot_be_confirmed_is_not_added(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    arrange: object,
    status: int,
    code: ErrorCode,
) -> None:
    arrange(fake)  # type: ignore[operator]
    before = await trip_state(db_session, shared_trip.id)

    response = await _add(client, shared_trip, editor, "gone", 1)

    assert response.status_code == status, response.text
    assert response.json()["code"] == code
    assert await trip_state(db_session, shared_trip.id) == before


async def test_a_rate_limited_provider_passes_retry_after_on(
    client: httpx.AsyncClient,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
) -> None:
    fake.offer_errors["hotel"] = ProviderRateLimited("Slow down.", "req-7", retry_after=12)

    response = await _add(client, shared_trip, editor, "hotel", 1)

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "12"
    assert response.json()["details"] == {"provider_request_id": "req-7"}


async def test_the_same_offer_cannot_be_added_twice(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
) -> None:
    fake.offers["hotel"] = _offer("hotel")
    assert (await _add(client, shared_trip, editor, "hotel", 1)).status_code == 201
    before = await trip_state(db_session, shared_trip.id)

    response = await _add(client, shared_trip, editor, "hotel", 2)

    assert response.status_code == 409
    assert response.json()["code"] == ErrorCode.ITEM_ALREADY_IN_ITINERARY
    assert await trip_state(db_session, shared_trip.id) == before


async def test_a_stale_version_is_a_conflict_and_changes_nothing(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
) -> None:
    fake.offers.update(first=_offer("first"), second=_offer("second"))
    assert (await _add(client, shared_trip, editor, "first", 1)).status_code == 201
    before = await trip_state(db_session, shared_trip.id)

    response = await _add(client, shared_trip, editor, "second", 1)

    assert response.status_code == 409
    assert response.json()["code"] == ErrorCode.VERSION_CONFLICT
    details = response.json()["details"]
    assert details["current_version"] == 2
    assert [(event["kind"], event["trip_version"]) for event in details["events"]] == [
        (TripEventKind.ITEM_ADDED, 2)
    ]
    assert details["events"][0]["payload"]["offer_id"] == "first"
    assert await trip_state(db_session, shared_trip.id) == before


async def test_parallel_adds_with_the_same_version_save_exactly_one(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
) -> None:
    fake.offers.update(first=_offer("first"), second=_offer("second"))

    responses = await asyncio.gather(
        _add(client, shared_trip, editor, "first", 1),
        _add(client, shared_trip, editor, "second", 1),
    )

    assert sorted(response.status_code for response in responses) == [201, 409]
    state = await trip_state(db_session, shared_trip.id)
    assert state.version == 2
    assert len(state.items) == 1
    assert [kind for kind, _, _ in state.events].count(TripEventKind.ITEM_ADDED) == 1


async def test_removing_an_item_logs_what_it_was(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    clock: FrozenClock,
) -> None:
    keep = await insert_item(db_session, shared_trip.id, _offer("keep"), clock.now())
    drop = await insert_item(db_session, shared_trip.id, _offer("drop"), clock.now())

    response = await client.delete(
        f"{_items_url(shared_trip)}/{drop}", params={"expected_version": 1}, headers=editor
    )

    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["items"]] == [keep]
    state = await trip_state(db_session, shared_trip.id)
    assert (state.version, state.items) == (2, ["keep"])
    kind, _, payload = state.events[-1]
    assert kind == TripEventKind.ITEM_REMOVED
    assert payload["item_id"] == drop
    assert payload["offer_id"] == "drop"


async def test_removing_an_item_of_another_trip_is_not_found(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
) -> None:
    before = await trip_state(db_session, shared_trip.id)

    response = await client.delete(
        f"{_items_url(shared_trip)}/{uuid.uuid4()}", params={"expected_version": 1}, headers=editor
    )

    assert response.status_code == 404
    assert response.json()["code"] == ErrorCode.ITEM_NOT_FOUND
    assert await trip_state(db_session, shared_trip.id) == before


async def test_items_are_listed_by_schedule_not_by_when_they_were_added(
    client: httpx.AsyncClient,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
) -> None:
    fake.offers.update(
        late=_offer(
            "late",
            starts_at=datetime(2030, 6, 12, 9, 0, tzinfo=UTC),
            ends_at=datetime(2030, 6, 12, 10, 0, tzinfo=UTC),
        ),
        # 08:00 at -04:00 is 12:00 UTC: after "early" below, despite the earlier wall time.
        local=_offer(
            "local",
            starts_at=datetime(2030, 6, 11, 8, 0, tzinfo=SANTIAGO),
            ends_at=datetime(2030, 6, 11, 9, 0, tzinfo=SANTIAGO),
        ),
        early=_offer(
            "early",
            starts_at=datetime(2030, 6, 11, 10, 0, tzinfo=UTC),
            ends_at=datetime(2030, 6, 11, 11, 0, tzinfo=UTC),
        ),
    )

    version = 1
    for offer_id in ["late", "local", "early"]:
        response = await _add(client, shared_trip, editor, offer_id, version)
        assert response.status_code == 201, response.text
        version = response.json()["trip_version"]

    listed = (await client.get(_items_url(shared_trip), headers=editor)).json()["items"]
    assert [item["offer"]["id"] for item in listed] == ["early", "local", "late"]


async def test_a_quote_past_valid_until_reads_as_an_expired_estimate(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    clock: FrozenClock,
) -> None:
    offer = _offer("tour")
    await insert_item(db_session, shared_trip.id, offer, clock.now())
    clock.current = offer.valid_until

    body = (await client.get(_items_url(shared_trip), headers=editor)).json()

    assert body["items"][0]["price_basis"] == PriceBasis.EXPIRED_ESTIMATE
    assert IssueCode.EXPIRED_QUOTE in {issue["code"] for issue in body["issues"]}
    assert body["budget"]["expired_estimate"] == body["budget"]["projected_total"] == "420.00"
    assert body["budget"]["estimate"] == "0.00"
