"""Booking request: the intent and its submission job commit together before the provider is
asked to book, a repeated or concurrent intent creates one booking, stale terms are refused,
and the accepted terms are the provider's, stored once."""

import asyncio
import uuid
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bookings import service as bookings_service
from app.bookings.constants import BookingStatus
from app.bookings.models import Booking
from app.core.errors import ErrorCode
from app.jobs.constants import JobKind, JobStatus
from app.jobs.models import Job
from app.provider.factory import get_travel_provider
from app.provider.interface import Category, Offer, ProviderUnavailable, SearchQuery
from app.provider.snapshot import dump_offer
from app.trips.constants import TripEventKind
from app.trips.models import TripEvent
from tests.conftest import (
    FrozenClock,
    SharedTrip,
    auth_headers,
    insert_booking,
    insert_item,
    row_counts,
    trip_payload,
    trip_state,
)
from tests.fake_provider import FAKE_REQUEST_ID, FakeTravelProvider, make_offer

_QUERY = SearchQuery(
    category=Category.ACTIVITY,
    destination="Lisbon",
    starts_on=date(2030, 6, 11),
    ends_on=date(2030, 6, 11),
    travelers=3,
)
OFFER = make_offer(_QUERY, offer_id="tour")
OTHER_OFFER = make_offer(_QUERY, offer_id="cruise", price="150.00")


@pytest.fixture
def fake(app: FastAPI) -> FakeTravelProvider:
    provider = FakeTravelProvider(offers={OFFER.id: OFFER, OTHER_OFFER.id: OTHER_OFFER})
    app.dependency_overrides[get_travel_provider] = lambda: provider
    return provider


@pytest.fixture
async def editor(client: httpx.AsyncClient, shared_trip: SharedTrip) -> dict[str, str]:
    return await auth_headers(client, "editor")


@pytest.fixture
async def item_id(db_session: AsyncSession, shared_trip: SharedTrip, clock: FrozenClock) -> str:
    return await insert_item(db_session, shared_trip.id, OFFER, clock.now())


def _body(item_id: str, offer: Offer = OFFER, **overrides: Any) -> dict[str, Any]:
    return {
        "intent_id": str(uuid.uuid4()),
        "item_id": item_id,
        "offer_id": offer.id,
        "revision": offer.revision,
        "price": str(offer.price),
    } | overrides


async def _request(
    client: httpx.AsyncClient,
    trip_id: str,
    headers: dict[str, str],
    body: dict[str, Any],
) -> httpx.Response:
    return await client.post(f"/trips/{trip_id}/bookings", json=body, headers=headers)


async def _bookings(app: FastAPI) -> list[Booking]:
    async with app.state.sessionmaker() as fresh:
        return list(await fresh.scalars(select(Booking).order_by(Booking.created_at)))


async def _jobs(app: FastAPI) -> list[Job]:
    async with app.state.sessionmaker() as fresh:
        return list(await fresh.scalars(select(Job)))


async def test_a_request_stores_the_providers_current_terms_and_queues_one_submission(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    item_id: str,
    clock: FrozenClock,
) -> None:
    # The user accepted 455.50 at review; the provider's offer also renamed the option since
    # the item was quoted, and the stored snapshot must follow the provider, not the quote.
    current = replace(OFFER, price=Decimal("455.50"), revision="rev-2", title="Renamed tour")
    fake.offers[OFFER.id] = current
    version_before = (await trip_state(db_session, shared_trip.id)).version

    response = await client.post(
        f"/trips/{shared_trip.id}/bookings",
        json=_body(item_id, current),
        headers=editor | {"X-Request-ID": "booking-request-1"},
    )

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == BookingStatus.SUBMITTING
    assert body["item_id"] == item_id
    assert body["trip_id"] == shared_trip.id
    assert body["accepted_price"] == "455.50"
    assert body["currency"] == "USD"
    assert body["accepted_revision"] == "rev-2"
    assert body["offer"]["title"] == "Renamed tour"
    assert body["offer"]["price"] == "455.50"
    assert body["next_check_at"] == clock.now().isoformat().replace("+00:00", "Z")
    assert body["provider_booking_id"] is None
    assert not {"client_reference", "idempotency_key", "correlation_id"} & body.keys()

    # A fresh session sees the intent and its job, and nothing was sent to the provider.
    [booking] = await _bookings(app)
    assert str(booking.id) == body["id"]
    assert booking.status == BookingStatus.SUBMITTING
    assert booking.accepted_offer == dump_offer(current)
    assert booking.accepted_price == Decimal("455.50")
    assert booking.client_reference and booking.idempotency_key
    assert booking.client_reference != booking.idempotency_key
    assert booking.correlation_id == "booking-request-1"
    [job] = await _jobs(app)
    assert job.kind == JobKind.SUBMIT_BOOKING
    assert job.status == JobStatus.QUEUED
    assert job.payload == {"booking_id": body["id"], "step": 0}
    assert job.run_at == clock.now()
    assert job.correlation_id == booking.correlation_id
    assert fake.booking_requests == []
    assert fake.offer_requests == [OFFER.id]

    state = await trip_state(db_session, shared_trip.id)
    assert state.version == version_before
    kind, version, payload = state.events[-1]
    assert (kind, version) == (TripEventKind.BOOKING_REQUESTED, version_before)
    assert payload == {
        "booking_id": body["id"],
        "item_id": item_id,
        "offer_id": OFFER.id,
        "title": "Renamed tour",
        "price": "455.50",
    }
    async with app.state.sessionmaker() as fresh:
        actor = await fresh.scalar(
            select(TripEvent.actor_id).where(TripEvent.kind == TripEventKind.BOOKING_REQUESTED)
        )
    assert str(actor) == shared_trip.user_ids["editor"]


async def test_the_accepted_terms_do_not_follow_later_provider_changes(
    app: FastAPI,
    client: httpx.AsyncClient,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    item_id: str,
) -> None:
    body = _body(item_id)
    assert (await _request(client, shared_trip.id, editor, body)).status_code == 202

    fake.offers[OFFER.id] = replace(OFFER, price=Decimal("999.00"), revision="rev-9")
    repeated = await _request(client, shared_trip.id, editor, body)

    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["accepted_price"] == "420.00"
    [booking] = await _bookings(app)
    assert booking.accepted_price == Decimal("420.00")
    assert booking.accepted_revision == OFFER.revision
    assert booking.accepted_offer == dump_offer(OFFER)


@pytest.mark.parametrize("failing_step", ["enqueue_job", "record_trip_event"])
async def test_a_failure_before_commit_leaves_neither_the_intent_nor_the_job(
    app: FastAPI,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    item_id: str,
    monkeypatch: pytest.MonkeyPatch,
    failing_step: str,
) -> None:
    async def fail(*_: Any, **__: Any) -> None:
        raise RuntimeError("simulated failure after the booking insert")

    monkeypatch.setattr(bookings_service, failing_step, fail)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as raw_client:
        response = await _request(raw_client, shared_trip.id, editor, _body(item_id))

    assert response.status_code == 500
    assert await _bookings(app) == []
    assert await _jobs(app) == []
    assert fake.booking_requests == []

    # Nothing is left behind that would block the user's next attempt.
    monkeypatch.undo()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as retry_client:
        retried = await _request(retry_client, shared_trip.id, editor, _body(item_id))
    assert retried.status_code == 202, retried.text


async def test_repeating_an_intent_returns_the_same_booking_without_a_second_job(
    app: FastAPI,
    client: httpx.AsyncClient,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    item_id: str,
) -> None:
    body = _body(item_id)
    first = await _request(client, shared_trip.id, editor, body)
    second = await _request(client, shared_trip.id, editor, body)

    assert (first.status_code, second.status_code) == (202, 200)
    assert second.json() == first.json()
    assert len(await _bookings(app)) == 1
    assert len(await _jobs(app)) == 1
    assert fake.offer_requests == [OFFER.id]

    conflicting = await _request(client, shared_trip.id, editor, body | {"price": "421.00"})

    assert conflicting.status_code == 409
    assert conflicting.json()["code"] == ErrorCode.BOOKING_INTENT_CONFLICT
    assert len(await _bookings(app)) == 1
    assert len(await _jobs(app)) == 1


async def test_an_intent_id_from_another_trip_is_a_new_intent(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    fake: FakeTravelProvider,
    item_id: str,
    clock: FrozenClock,
) -> None:
    organizer = await auth_headers(client, "organizer")
    other = await client.post("/trips", json=trip_payload(name="Other"), headers=organizer)
    other_trip = other.json()["id"]
    other_item = await insert_item(db_session, other_trip, OFFER, clock.now())
    intent_id = str(uuid.uuid4())

    here = await _request(client, shared_trip.id, organizer, _body(item_id, intent_id=intent_id))
    there = await _request(client, other_trip, organizer, _body(other_item, intent_id=intent_id))

    assert (here.status_code, there.status_code) == (202, 202)
    assert there.json()["id"] != here.json()["id"]
    assert there.json()["trip_id"] == other_trip
    assert len(await _bookings(app)) == 2
    assert len(await _jobs(app)) == 2


def _gate_offer_reads(fake: FakeTravelProvider, parties: int) -> None:
    """Holds every live offer read until `parties` requests are waiting, so concurrent
    requests have all passed their checks before any of them writes."""
    barrier = asyncio.Barrier(parties)
    read = fake.get_offer

    async def gated(offer_id: str) -> Offer:
        await asyncio.wait_for(barrier.wait(), timeout=10)
        return await read(offer_id)

    fake.get_offer = gated  # type: ignore[method-assign]


async def test_concurrent_identical_requests_create_one_booking_and_one_job(
    app: FastAPI,
    client: httpx.AsyncClient,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    item_id: str,
) -> None:
    _gate_offer_reads(fake, 2)
    body = _body(item_id)

    responses = await asyncio.gather(
        _request(client, shared_trip.id, editor, body),
        _request(client, shared_trip.id, editor, body),
    )

    assert sorted(r.status_code for r in responses) == [200, 202], [r.text for r in responses]
    assert responses[0].json()["id"] == responses[1].json()["id"]
    assert len(await _bookings(app)) == 1
    assert len(await _jobs(app)) == 1
    assert len(fake.offer_requests) == 2


async def test_concurrent_intents_for_one_item_create_one_booking(
    app: FastAPI,
    client: httpx.AsyncClient,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    item_id: str,
) -> None:
    _gate_offer_reads(fake, 2)

    responses = await asyncio.gather(
        _request(client, shared_trip.id, editor, _body(item_id)),
        _request(client, shared_trip.id, editor, _body(item_id)),
    )

    assert sorted(r.status_code for r in responses) == [202, 409], [r.text for r in responses]
    [refused] = [r for r in responses if r.status_code == 409]
    assert refused.json()["code"] == ErrorCode.ITEM_HAS_ACTIVE_BOOKING
    assert len(await _bookings(app)) == 1
    assert len(await _jobs(app)) == 1


async def test_concurrent_reuse_of_one_intent_for_two_items_creates_one_booking(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    item_id: str,
    clock: FrozenClock,
) -> None:
    other_item = await insert_item(db_session, shared_trip.id, OTHER_OFFER, clock.now())
    _gate_offer_reads(fake, 2)
    intent_id = str(uuid.uuid4())

    # The two items are locked separately, so only the intent's unique key can stop this.
    responses = await asyncio.gather(
        _request(client, shared_trip.id, editor, _body(item_id, intent_id=intent_id)),
        _request(
            client, shared_trip.id, editor, _body(other_item, OTHER_OFFER, intent_id=intent_id)
        ),
    )

    assert sorted(r.status_code for r in responses) == [202, 409], [r.text for r in responses]
    [refused] = [r for r in responses if r.status_code == 409]
    assert refused.json()["code"] == ErrorCode.BOOKING_INTENT_CONFLICT
    assert len(await _bookings(app)) == 1
    assert len(await _jobs(app)) == 1


@pytest.mark.parametrize("status", [BookingStatus.FAILED, BookingStatus.REJECTED])
async def test_an_item_whose_last_booking_did_not_succeed_can_be_booked_again(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    item_id: str,
    clock: FrozenClock,
    status: BookingStatus,
) -> None:
    old_id = await insert_booking(db_session, shared_trip.id, item_id, OFFER, status, clock.now())

    response = await _request(client, shared_trip.id, editor, _body(item_id))

    assert response.status_code == 202, response.text
    old, new = await _bookings(app)
    assert str(old.id) == old_id
    assert old.status == status
    assert str(new.id) == response.json()["id"]
    assert new.client_reference != old.client_reference
    assert new.idempotency_key != old.idempotency_key
    assert len(await _jobs(app)) == 1


async def test_an_item_with_an_active_booking_is_refused_before_the_provider_is_asked(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    item_id: str,
    clock: FrozenClock,
) -> None:
    await insert_booking(
        db_session, shared_trip.id, item_id, OFFER, BookingStatus.UNKNOWN, clock.now()
    )
    before = await row_counts(app)

    response = await _request(client, shared_trip.id, editor, _body(item_id))

    assert response.status_code == 409
    assert response.json()["code"] == ErrorCode.ITEM_HAS_ACTIVE_BOOKING
    assert fake.offer_requests == []
    assert await row_counts(app) == before


def _changed_revision(fake: FakeTravelProvider) -> None:
    fake.offers[OFFER.id] = replace(OFFER, revision="rev-2")


def _changed_price(fake: FakeTravelProvider) -> None:
    fake.offers[OFFER.id] = replace(OFFER, price=Decimal("455.50"), revision="rev-2")


def _changed_price_only(fake: FakeTravelProvider) -> None:
    fake.offers[OFFER.id] = replace(OFFER, price=Decimal("455.50"))


@pytest.mark.parametrize("change", [_changed_revision, _changed_price, _changed_price_only])
async def test_terms_that_changed_since_review_are_refused_with_the_current_terms(
    app: FastAPI,
    client: httpx.AsyncClient,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    item_id: str,
    change: Any,
) -> None:
    change(fake)
    current = fake.offers[OFFER.id]
    before = await row_counts(app)

    response = await _request(client, shared_trip.id, editor, _body(item_id))

    assert response.status_code == 409, response.text
    assert response.json()["code"] == ErrorCode.OFFER_CHANGED
    details = response.json()["details"]["current"]
    assert details["price"] == str(current.price)
    assert details["revision"] == current.revision
    assert details["available"] is True
    assert datetime.fromisoformat(details["valid_until"]) == current.valid_until
    assert await row_counts(app) == before


async def test_refused_requests_store_nothing(
    app: FastAPI,
    client: httpx.AsyncClient,
    shared_trip: SharedTrip,
    editor: dict[str, str],
    fake: FakeTravelProvider,
    item_id: str,
) -> None:
    before = await row_counts(app)

    fake.offers[OFFER.id] = replace(OFFER, available=False)
    unavailable = await _request(client, shared_trip.id, editor, _body(item_id))
    fake.offers[OFFER.id] = OFFER
    fake.offer_errors[OFFER.id] = ProviderUnavailable("down", FAKE_REQUEST_ID, retry_after=4)
    outage = await _request(client, shared_trip.id, editor, _body(item_id))
    del fake.offer_errors[OFFER.id]
    del fake.offers[OFFER.id]
    gone = await _request(client, shared_trip.id, editor, _body(item_id))
    wrong_offer = await _request(
        client, shared_trip.id, editor, _body(item_id, offer_id=OTHER_OFFER.id)
    )

    assert (unavailable.status_code, unavailable.json()["code"]) == (
        409,
        ErrorCode.OFFER_UNAVAILABLE,
    )
    assert (outage.status_code, outage.json()["code"]) == (503, ErrorCode.PROVIDER_UNAVAILABLE)
    assert outage.json()["details"] == {"provider_request_id": FAKE_REQUEST_ID}
    assert outage.headers["Retry-After"] == "4"
    assert (gone.status_code, gone.json()["code"]) == (404, ErrorCode.OFFER_NOT_FOUND)
    assert wrong_offer.status_code == 422
    assert wrong_offer.json()["details"]["fields"][0]["field"] == "body.offer_id"
    assert await row_counts(app) == before
    assert fake.booking_requests == []


async def test_an_item_of_another_trip_is_not_found_and_a_viewer_creates_nothing(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    fake: FakeTravelProvider,
    item_id: str,
    clock: FrozenClock,
) -> None:
    organizer = await auth_headers(client, "organizer")
    other = await client.post("/trips", json=trip_payload(name="Other"), headers=organizer)
    other_item = await insert_item(db_session, other.json()["id"], OFFER, clock.now())
    before = await row_counts(app)

    foreign = await _request(client, shared_trip.id, organizer, _body(other_item))
    viewer = await _request(
        client, shared_trip.id, await auth_headers(client, "viewer"), _body(item_id)
    )

    assert (foreign.status_code, foreign.json()["code"]) == (404, ErrorCode.ITEM_NOT_FOUND)
    assert (viewer.status_code, viewer.json()["code"]) == (403, ErrorCode.FORBIDDEN)
    assert await row_counts(app) == before
    assert fake.offer_requests == []
