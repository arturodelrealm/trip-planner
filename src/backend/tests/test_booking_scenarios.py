"""Booking guarantees end to end: the REST API, the worker's handlers and the real provider
mock over HTTP. Mock behavior is armed through `/_control` in test setup only; time moves
through the app's frozen clock and the mock's clock control, never by sleeping."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bookings.constants import BookingStatus, RejectionCode, ReviewField
from app.bookings.handlers import booking_request
from app.bookings.models import Booking
from app.core.config import Settings
from app.core.errors import ErrorCode
from app.jobs.constants import JobKind, JobStatus
from app.jobs.models import Job
from app.jobs.registry import build_registry
from app.jobs.service import enqueue_job
from app.jobs.worker import claim_next, run_once
from app.provider.factory import build_travel_provider
from app.provider.interface import ProviderNotFound, TravelProvider
from tests.conftest import (
    PROVIDER_TEST_BASE_URL,
    PROVIDER_TOKEN,
    FrozenClock,
    MockControl,
    auth_headers,
    make_settings,
    trip_payload,
    trip_state,
    worker_options,
)

ATACAMA = "San Pedro de Atacama"
FLAKY_PRICE = "altiplano-atacama-adobe"
HOSTEL = "altiplano-atacama-hostel"
SUITES = "altiplano-atacama-suites"
LEASE = timedelta(seconds=300)
# Below the mock's Retry-After (5 s), so a delay of 5 s proves Retry-After was honored.
POLL_BASE_SECONDS = 1


@dataclass
class Worker:
    """The worker's handlers bound to an HTTP provider that talks to the test mock."""

    app: FastAPI
    provider: TravelProvider
    clock: FrozenClock
    settings: Settings

    async def run(self) -> bool:
        registry = build_registry(self.settings, self.provider, self.clock)
        return await run_once(self.app.state.sessionmaker, registry, self.clock, worker_options())

    async def run_due(self) -> None:
        """Runs every job that is due now, including follow-ups due immediately."""
        while await self.run():
            pass


async def _worker(
    app: FastAPI, clock: FrozenClock, database_url: str, **overrides: Any
) -> AsyncIterator[Worker]:
    settings = make_settings(database_url, booking_poll_base_seconds=POLL_BASE_SECONDS, **overrides)
    provider, close = build_travel_provider(settings)
    yield Worker(app, provider, clock, settings)
    await close()


@pytest.fixture
async def worker(
    app: FastAPI, clock: FrozenClock, migrated_database_url: str
) -> AsyncIterator[Worker]:
    async for bound in _worker(app, clock, migrated_database_url):
        yield bound


@pytest.fixture
async def editor(demo_users: None, client: httpx.AsyncClient) -> dict[str, str]:
    return await auth_headers(client, "editor")


@pytest.fixture
async def trip_id(client: httpx.AsyncClient, demo_users: None, editor: dict[str, str]) -> str:
    organizer = await auth_headers(client, "organizer")
    created = await client.post(
        "/trips",
        json=trip_payload(
            destinations=[ATACAMA], starts_on="2031-01-10", ends_on="2031-01-14", travelers=3
        ),
        headers=organizer,
    )
    assert created.status_code == 201, created.text
    trip: str = created.json()["id"]
    shared = await client.post(
        f"/trips/{trip}/members",
        json={"username": "editor", "role": "editor", "expected_version": 1},
        headers=organizer,
    )
    assert shared.status_code == 201, shared.text
    return trip


async def _add_item(
    client: httpx.AsyncClient, trip_id: str, headers: dict[str, str], template: str
) -> str:
    """Searches the mock, then adds the template's offer through the API (its first quote
    retrieval). Returns the item id."""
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
    version = (await client.get(f"/trips/{trip_id}", headers=headers)).json()["version"]
    added = await client.post(
        f"/trips/{trip_id}/items",
        json={"offer_id": offer_id, "expected_version": version},
        headers=headers,
    )
    assert added.status_code == 201, added.text
    [item] = [item for item in added.json()["items"] if item["offer"]["id"] == offer_id]
    return str(item["id"])


async def _review(
    client: httpx.AsyncClient, trip_id: str, item_id: str, headers: dict[str, str]
) -> dict[str, Any]:
    response = await client.post(
        f"/trips/{trip_id}/items/{item_id}/booking-review", headers=headers
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def _request(
    client: httpx.AsyncClient,
    trip_id: str,
    item_id: str,
    headers: dict[str, str],
    offer: dict[str, Any],
) -> httpx.Response:
    return await client.post(
        f"/trips/{trip_id}/bookings",
        json={
            "intent_id": str(uuid.uuid4()),
            "item_id": item_id,
            "offer_id": offer["id"],
            "revision": offer["revision"],
            "price": offer["price"],
        },
        headers=headers,
    )


async def _book(
    client: httpx.AsyncClient, trip_id: str, item_id: str, headers: dict[str, str]
) -> str:
    """Reviews the item and books it at the reviewed terms. Returns the booking id."""
    review = await _review(client, trip_id, item_id, headers)
    response = await _request(client, trip_id, item_id, headers, review["offer"])
    assert response.status_code == 202, response.text
    assert response.json()["status"] == BookingStatus.SUBMITTING
    return str(response.json()["id"])


async def _get(
    client: httpx.AsyncClient, trip_id: str, booking_id: str, headers: dict[str, str]
) -> dict[str, Any]:
    response = await client.get(f"/trips/{trip_id}/bookings/{booking_id}", headers=headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def _stored(app: FastAPI, booking_id: str) -> Booking:
    async with app.state.sessionmaker() as fresh:
        booking: Booking | None = await fresh.get(Booking, uuid.UUID(booking_id))
    assert booking is not None
    return booking


async def _jobs(app: FastAPI, status: JobStatus | None = None) -> list[Job]:
    async with app.state.sessionmaker() as fresh:
        jobs = list(await fresh.scalars(select(Job).order_by(Job.created_at, Job.run_at)))
    return [job for job in jobs if status is None or job.status == status]


async def _assert_one_provider_booking(worker: Worker, booking: Booking) -> None:
    """Exactly one provider booking for this intent: found by reference with the stored id,
    and replaying the stored request returns that same booking."""
    assert booking.provider_booking_id is not None
    by_reference = await worker.provider.get_booking_by_reference(booking.client_reference)
    assert by_reference.id == booking.provider_booking_id
    replayed = await worker.provider.create_booking(booking_request(booking))
    assert replayed.id == booking.provider_booking_id


async def test_the_intent_and_its_job_exist_before_the_provider_hears_of_it(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_id: str,
    editor: dict[str, str],
    worker: Worker,
    mock_control: MockControl,
) -> None:
    item_id = await _add_item(client, trip_id, editor, HOSTEL)

    booking_id = await _book(client, trip_id, item_id, editor)

    booking = await _stored(app, booking_id)
    assert booking.status == BookingStatus.SUBMITTING
    [job] = await _jobs(app)
    assert (job.kind, job.status) == (JobKind.SUBMIT_BOOKING, JobStatus.QUEUED)
    assert job.payload == {"booking_id": booking_id, "step": 0}
    with pytest.raises(ProviderNotFound):
        await worker.provider.get_booking_by_reference(booking.client_reference)


async def test_a_lost_response_becomes_unknown_then_reconciles_to_one_confirmed_booking(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_id: str,
    editor: dict[str, str],
    clock: FrozenClock,
    migrated_database_url: str,
    mock_control: MockControl,
) -> None:
    item_id = await _add_item(client, trip_id, editor, HOSTEL)
    booking_id = await _book(client, trip_id, item_id, editor)
    await mock_control.call("POST", "next-booking", {"outcome": "confirmed", "lostResponse": True})

    # The app gives up well before the mock answers; the mock has already stored the booking.
    async for worker in _worker(
        app, clock, migrated_database_url, provider_read_timeout_seconds=0.5
    ):
        await worker.run()
        unknown = await _get(client, trip_id, booking_id, editor)
        assert unknown["status"] == BookingStatus.UNKNOWN
        [check] = await _jobs(app, JobStatus.QUEUED)
        assert check.kind == JobKind.CHECK_BOOKING

        clock.advance(timedelta(minutes=1))
        await worker.run()

        confirmed = await _get(client, trip_id, booking_id, editor)
        assert confirmed["status"] == BookingStatus.CONFIRMED
        assert confirmed["next_check_at"] is None
        await _assert_one_provider_booking(worker, await _stored(app, booking_id))


async def _unknown_without_submission(app: FastAPI, booking_id: str, clock: FrozenClock) -> None:
    """Models a submission whose outcome was lost before it reached the provider: the booking
    is `unknown`, and only a check is queued."""
    async with app.state.sessionmaker() as session:
        await session.execute(delete(Job))
        booking = await session.get(Booking, uuid.UUID(booking_id))
        assert booking is not None
        booking.status = BookingStatus.UNKNOWN
        await enqueue_job(
            session, JobKind.CHECK_BOOKING, {"booking_id": booking_id, "step": 0}, clock=clock
        )
        await session.commit()


async def test_a_reference_the_provider_does_not_know_is_replayed_and_the_outcome_adopted(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_id: str,
    editor: dict[str, str],
    clock: FrozenClock,
    worker: Worker,
    mock_control: MockControl,
) -> None:
    item_id = await _add_item(client, trip_id, editor, HOSTEL)
    booking_id = await _book(client, trip_id, item_id, editor)
    await _unknown_without_submission(app, booking_id, clock)

    await worker.run()

    booking = await _stored(app, booking_id)
    assert booking.status == BookingStatus.CONFIRMED
    await _assert_one_provider_booking(worker, booking)


async def test_a_replay_refused_on_changed_terms_rejects_the_booking(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_id: str,
    editor: dict[str, str],
    clock: FrozenClock,
    worker: Worker,
    mock_control: MockControl,
) -> None:
    item_id = await _add_item(client, trip_id, editor, HOSTEL)
    booking_id = await _book(client, trip_id, item_id, editor)
    booking = await _stored(app, booking_id)
    await _unknown_without_submission(app, booking_id, clock)
    await mock_control.call(
        "POST", f"offers/{booking.offer_id}", {"price": str(booking.accepted_price + 25)}
    )

    await worker.run()

    rejected = await _get(client, trip_id, booking_id, editor)
    assert rejected["status"] == BookingStatus.REJECTED
    assert rejected["failure_code"] == RejectionCode.OFFER_CHANGED
    with pytest.raises(ProviderNotFound):
        await worker.provider.get_booking_by_reference(booking.client_reference)


# The mock's 429 asks for 5 s, longer than the 1 s backoff of the first retry; its 503 sends no
# Retry-After, so the backoff applies.
@pytest.mark.parametrize(("mode", "delay"), [("rate_limited", 5), ("unavailable", 1)])
async def test_429_and_503_keep_submitting_and_retry_the_same_key_after_retry_after(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_id: str,
    editor: dict[str, str],
    clock: FrozenClock,
    worker: Worker,
    mock_control: MockControl,
    mode: str,
    delay: int,
) -> None:
    item_id = await _add_item(client, trip_id, editor, HOSTEL)
    booking_id = await _book(client, trip_id, item_id, editor)
    key = (await _stored(app, booking_id)).idempotency_key
    await mock_control.call("POST", "failure", {"mode": mode})

    await worker.run()

    assert (await _stored(app, booking_id)).status == BookingStatus.SUBMITTING
    [retry] = await _jobs(app, JobStatus.QUEUED)
    assert (retry.kind, retry.payload["step"]) == (JobKind.SUBMIT_BOOKING, 1)
    assert retry.run_at == clock.now() + timedelta(seconds=delay)

    await mock_control.call("POST", "failure", {"mode": "none"})
    clock.advance(timedelta(seconds=delay - 0.5))
    assert await worker.run() is False  # not due before then
    clock.advance(timedelta(seconds=0.5))
    await worker.run()

    booking = await _stored(app, booking_id)
    assert booking.status == BookingStatus.CONFIRMED
    assert booking.idempotency_key == key
    await _assert_one_provider_booking(worker, booking)


@pytest.mark.parametrize(
    ("override", "code"),
    [
        ({"price": "999.00"}, RejectionCode.OFFER_CHANGED),
        ({"available": False}, RejectionCode.OFFER_UNAVAILABLE),
    ],
    ids=["changed", "unavailable"],
)
async def test_terms_the_provider_refuses_reject_the_booking_unlike_an_unknown_one(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_id: str,
    editor: dict[str, str],
    clock: FrozenClock,
    worker: Worker,
    mock_control: MockControl,
    override: dict[str, Any],
    code: RejectionCode,
) -> None:
    refused_item = await _add_item(client, trip_id, editor, HOSTEL)
    uncertain_item = await _add_item(client, trip_id, editor, SUITES)
    refused = await _book(client, trip_id, refused_item, editor)
    uncertain = await _book(client, trip_id, uncertain_item, editor)
    await _unknown_without_submission(app, uncertain, clock)  # its check stays queued
    async with app.state.sessionmaker() as session:
        await enqueue_job(
            session, JobKind.SUBMIT_BOOKING, {"booking_id": refused, "step": 0}, clock=clock
        )
        await session.commit()
    offer_id = (await _stored(app, refused)).offer_id
    await mock_control.call("POST", f"offers/{offer_id}", override)

    # Only the submission runs: the check of the other booking is held back by the clock.
    async with app.state.sessionmaker() as session:
        check = await session.scalar(select(Job).where(Job.kind == JobKind.CHECK_BOOKING))
        assert check is not None
        check.run_at = clock.now() + timedelta(hours=1)
        await session.commit()
    await worker.run()

    listed = (await client.get(f"/trips/{trip_id}/bookings", headers=editor)).json()
    statuses = {booking["id"]: booking for booking in listed}
    assert statuses[refused]["status"] == BookingStatus.REJECTED
    assert statuses[refused]["failure_code"] == code
    assert statuses[uncertain]["status"] == BookingStatus.UNKNOWN
    assert statuses[uncertain]["failure_code"] is None


@pytest.mark.parametrize(
    ("outcome", "status"),
    [
        ("pending_then_confirmed", BookingStatus.CONFIRMED),
        ("pending_then_failed", BookingStatus.FAILED),
    ],
)
async def test_a_pending_booking_is_polled_until_it_confirms_or_fails(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_id: str,
    editor: dict[str, str],
    clock: FrozenClock,
    worker: Worker,
    mock_control: MockControl,
    outcome: str,
    status: BookingStatus,
) -> None:
    item_id = await _add_item(client, trip_id, editor, HOSTEL)
    booking_id = await _book(client, trip_id, item_id, editor)
    await mock_control.call("POST", "next-booking", {"outcome": outcome})

    await worker.run()
    pending = await _get(client, trip_id, booking_id, editor)
    assert pending["status"] == BookingStatus.PENDING
    assert pending["next_check_at"] is not None

    # Still pending at the provider: the poll reschedules.
    clock.advance(timedelta(seconds=POLL_BASE_SECONDS))
    await worker.run()
    assert (await _get(client, trip_id, booking_id, editor))["status"] == BookingStatus.PENDING

    await mock_control.call("POST", "clock", {"advanceMinutes": 10})
    clock.advance(timedelta(minutes=5))
    await worker.run()

    settled = await _get(client, trip_id, booking_id, editor)
    assert settled["status"] == status
    assert settled["next_check_at"] is None
    if status == BookingStatus.FAILED:
        assert settled["failure_message"]
    assert await _jobs(app, JobStatus.QUEUED) == []


async def test_exhausted_checks_keep_unknown_until_check_again_resolves_it(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_id: str,
    editor: dict[str, str],
    clock: FrozenClock,
    migrated_database_url: str,
    mock_control: MockControl,
) -> None:
    item_id = await _add_item(client, trip_id, editor, HOSTEL)
    booking_id = await _book(client, trip_id, item_id, editor)
    await mock_control.call("POST", "next-booking", {"outcome": "confirmed", "lostResponse": True})

    async for worker in _worker(
        app, clock, migrated_database_url, provider_read_timeout_seconds=0.5, booking_max_checks=2
    ):
        await worker.run()  # lost response
        await mock_control.call("POST", "failure", {"mode": "unavailable"})
        for _ in range(2):
            clock.advance(timedelta(minutes=5))
            assert await worker.run() is True
        exhausted = await _get(client, trip_id, booking_id, editor)
        assert exhausted["status"] == BookingStatus.UNKNOWN
        assert exhausted["next_check_at"] is None
        assert await _jobs(app, JobStatus.QUEUED) == []

        await mock_control.call("POST", "failure", {"mode": "none"})
        again = await client.post(f"/trips/{trip_id}/bookings/{booking_id}/check", headers=editor)
        assert again.status_code == 202, again.text
        await worker.run()

        resolved = await _get(client, trip_id, booking_id, editor)
        assert resolved["status"] == BookingStatus.CONFIRMED
        await _assert_one_provider_booking(worker, await _stored(app, booking_id))


async def test_partial_outcomes_are_shown_per_item_with_their_next_steps(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    trip_id: str,
    editor: dict[str, str],
    worker: Worker,
    mock_control: MockControl,
) -> None:
    confirmed_item = await _add_item(client, trip_id, editor, HOSTEL)
    failed_item = await _add_item(client, trip_id, editor, SUITES)
    confirmed = await _book(client, trip_id, confirmed_item, editor)
    await worker.run()
    failed = await _book(client, trip_id, failed_item, editor)
    await mock_control.call("POST", "next-booking", {"outcome": "failed"})
    await worker.run()

    items = (await client.get(f"/trips/{trip_id}/items", headers=editor)).json()["items"]
    current = {item["id"]: item["bookings"][0] for item in items}
    assert current[confirmed_item]["id"] == confirmed
    assert current[confirmed_item]["status"] == BookingStatus.CONFIRMED
    assert current[failed_item]["id"] == failed
    assert current[failed_item]["status"] == BookingStatus.FAILED
    assert current[failed_item]["failure_message"]

    # The failed item can be booked again: a new intent and a second booking row.
    retry = await _book(client, trip_id, failed_item, editor)
    assert retry != failed
    history = (await client.get(f"/trips/{trip_id}/bookings", headers=editor)).json()
    assert {failed, retry} <= {booking["id"] for booking in history}

    version = (await trip_state(db_session, trip_id)).version
    blocked = await client.delete(
        f"/trips/{trip_id}/items/{confirmed_item}",
        params={"expected_version": version},
        headers=editor,
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == ErrorCode.ITEM_HAS_ACTIVE_BOOKING


async def test_a_failed_items_removal_keeps_its_booking_history(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    trip_id: str,
    editor: dict[str, str],
    worker: Worker,
    mock_control: MockControl,
) -> None:
    item_id = await _add_item(client, trip_id, editor, HOSTEL)
    failed = await _book(client, trip_id, item_id, editor)
    await mock_control.call("POST", "next-booking", {"outcome": "failed"})
    await worker.run()

    version = (await trip_state(db_session, trip_id)).version
    removed = await client.delete(
        f"/trips/{trip_id}/items/{item_id}", params={"expected_version": version}, headers=editor
    )

    assert removed.status_code == 200, removed.text
    [kept] = (await client.get(f"/trips/{trip_id}/bookings", headers=editor)).json()
    assert (kept["id"], kept["item_id"], kept["status"]) == (failed, None, BookingStatus.FAILED)


async def test_a_changed_price_needs_acceptance_and_stale_terms_are_refused(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_id: str,
    editor: dict[str, str],
    worker: Worker,
    mock_control: MockControl,
) -> None:
    item_id = await _add_item(client, trip_id, editor, FLAKY_PRICE)
    review = await _review(client, trip_id, item_id, editor)
    assert review["requires_acceptance"] is True
    [price_change] = [c for c in review["changes"] if c["field"] == ReviewField.PRICE]

    stale = await _request(
        client,
        trip_id,
        item_id,
        editor,
        review["offer"]
        | {"price": price_change["previous"], "revision": review["quoted"]["revision"]},
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == ErrorCode.OFFER_CHANGED
    assert (await client.get(f"/trips/{trip_id}/bookings", headers=editor)).json() == []

    accepted = await _request(client, trip_id, item_id, editor, review["offer"])
    assert accepted.status_code == 202, accepted.text
    booking_id = accepted.json()["id"]
    await worker.run()
    await mock_control.call("POST", f"offers/{review['offer']['id']}", {"price": "1.00"})

    booked = await _get(client, trip_id, booking_id, editor)
    assert booked["status"] == BookingStatus.CONFIRMED
    assert booked["accepted_price"] == review["offer"]["price"]
    assert booked["offer"]["price"] == review["offer"]["price"]
    assert Decimal(booked["accepted_price"]) != Decimal(price_change["previous"])


async def test_a_worker_crash_after_reaching_the_provider_does_not_duplicate_the_booking(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_id: str,
    editor: dict[str, str],
    clock: FrozenClock,
    worker: Worker,
    mock_control: MockControl,
) -> None:
    item_id = await _add_item(client, trip_id, editor, HOSTEL)
    booking_id = await _book(client, trip_id, item_id, editor)
    crashed = await claim_next(app.state.sessionmaker, clock, LEASE)
    assert crashed is not None
    # The crashed run sent the stored request, then died before writing anything.
    sent = await worker.provider.create_booking(booking_request(await _stored(app, booking_id)))

    clock.advance(LEASE + timedelta(seconds=1))
    await worker.run()

    booking = await _stored(app, booking_id)
    assert booking.status == BookingStatus.CONFIRMED
    assert booking.provider_booking_id == sent.id
    await _assert_one_provider_booking(worker, booking)
