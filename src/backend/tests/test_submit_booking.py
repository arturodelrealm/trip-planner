"""The submit_booking handler sends the stored request once per step, adopts what the provider
proved, keeps 429/503 retries on the same key, turns anything uncertain into `unknown` with a
check scheduled, never fails a booking without a provider body, and stays idempotent across
duplicate, stale, and crashed runs."""

import asyncio
import signal
import uuid
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
import respx
import structlog
from fastapi import FastAPI
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.bookings.constants import BookingStatus, RejectionCode
from app.bookings.handlers import booking_request
from app.bookings.models import Booking
from app.core.config import Settings
from app.jobs import worker
from app.jobs.constants import JobKind, JobStatus
from app.jobs.models import Job
from app.jobs.registry import build_registry
from app.jobs.service import enqueue_job
from app.jobs.worker import claim_next, run_once
from app.provider.http import HttpTravelProvider
from app.provider.interface import (
    BookingRequest,
    Category,
    ProviderBadRequest,
    ProviderBooking,
    ProviderBookingConflict,
    ProviderBookingStatus,
    ProviderError,
    ProviderOutcomeUnknown,
    ProviderRateLimited,
    ProviderUnauthorized,
    ProviderUnavailable,
    SearchQuery,
    TravelProvider,
)
from app.trips.constants import TripEventKind
from app.trips.models import TripEvent
from tests.conftest import (
    FrozenClock,
    SharedTrip,
    auth_headers,
    insert_booking,
    insert_item,
    make_settings,
    worker_options,
)
from tests.fake_provider import (
    FAKE_REQUEST_ID,
    SUPPLIER_DECLINED,
    BookingOperation,
    FakeTravelProvider,
    make_offer,
)

CORRELATION_ID = "req-booking-7"
LEASE = timedelta(seconds=300)
BASE = timedelta(seconds=5)

_QUERY = SearchQuery(
    category=Category.ACTIVITY,
    destination="Lisbon",
    starts_on=date(2030, 6, 11),
    ends_on=date(2030, 6, 11),
    travelers=3,
)
OFFER = make_offer(_QUERY, offer_id="tour")


@pytest.fixture
def fake() -> FakeTravelProvider:
    return FakeTravelProvider(offers={OFFER.id: OFFER})


@pytest.fixture
def settings(migrated_database_url: str) -> Settings:
    return make_settings(migrated_database_url)


@pytest.fixture
async def item_id(db_session: AsyncSession, shared_trip: SharedTrip, clock: FrozenClock) -> str:
    return await insert_item(db_session, shared_trip.id, OFFER, clock.now())


async def _queue_submission(
    db_session: AsyncSession,
    trip_id: str,
    item_id: str,
    clock: FrozenClock,
    status: BookingStatus = BookingStatus.SUBMITTING,
) -> str:
    """A booking intent and its first submission job, as the booking request stores them."""
    booking_id = await insert_booking(db_session, trip_id, item_id, OFFER, status, clock.now())
    await enqueue_job(
        db_session,
        JobKind.SUBMIT_BOOKING,
        {"booking_id": booking_id, "step": 0},
        clock=clock,
        correlation_id=CORRELATION_ID,
    )
    await db_session.commit()
    return booking_id


@pytest.fixture
async def booking_id(
    db_session: AsyncSession, shared_trip: SharedTrip, item_id: str, clock: FrozenClock
) -> str:
    return await _queue_submission(db_session, shared_trip.id, item_id, clock)


async def _run(
    app: FastAPI,
    provider: TravelProvider,
    clock: FrozenClock,
    settings: Settings,
    **options: Any,
) -> bool:
    registry = build_registry(settings, provider, clock)
    return await run_once(app.state.sessionmaker, registry, clock, worker_options(**options))


async def _booking(app: FastAPI, booking_id: str) -> Booking:
    async with app.state.sessionmaker() as fresh:
        booking: Booking | None = await fresh.get(Booking, uuid.UUID(booking_id))
    assert booking is not None
    return booking


async def _jobs(app: FastAPI) -> list[Job]:
    async with app.state.sessionmaker() as fresh:
        return list(await fresh.scalars(select(Job).order_by(Job.created_at, Job.run_at)))


async def _queued(app: FastAPI) -> list[Job]:
    return [job for job in await _jobs(app) if job.status == JobStatus.QUEUED]


async def _status_events(app: FastAPI) -> list[TripEvent]:
    async with app.state.sessionmaker() as fresh:
        return list(
            await fresh.scalars(
                select(TripEvent)
                .where(TripEvent.kind == TripEventKind.BOOKING_STATUS_CHANGED)
                .order_by(TripEvent.id)
            )
        )


def _transitions(events: list[TripEvent]) -> list[tuple[str, str]]:
    return [(event.payload["from"], event.payload["to"]) for event in events]


@pytest.mark.parametrize("outcome", [ProviderBookingStatus.CONFIRMED, ProviderBookingStatus.FAILED])
async def test_a_settled_provider_booking_is_adopted_as_received(
    app: FastAPI,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
    booking_id: str,
    item_id: str,
    outcome: ProviderBookingStatus,
) -> None:
    fake.booking_outcome = outcome

    assert await _run(app, fake, clock, settings) is True

    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus(outcome)
    assert booking.provider_booking_id == "fake-booking-1"
    assert booking.next_check_at is None
    if outcome == ProviderBookingStatus.FAILED:
        assert booking.failure_code == SUPPLIER_DECLINED
        assert booking.failure_message == "The supplier could not confirm this booking."
    else:
        assert (booking.failure_code, booking.failure_message) == (None, None)
    # The accepted terms are never rewritten by the handler.
    assert booking.accepted_price == OFFER.price
    assert booking.accepted_revision == OFFER.revision
    [job] = await _jobs(app)
    assert job.status == JobStatus.SUCCEEDED
    [event] = await _status_events(app)
    assert event.actor_id is None
    assert event.payload == {
        "booking_id": booking_id,
        "item_id": item_id,
        "from": BookingStatus.SUBMITTING,
        "to": outcome,
    }
    assert fake.booking_requests == [booking_request(booking)]


async def test_a_pending_booking_schedules_its_first_check(
    app: FastAPI,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
    booking_id: str,
) -> None:
    fake.booking_outcome = ProviderBookingStatus.PENDING

    await _run(app, fake, clock, settings)

    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus.PENDING
    assert booking.provider_booking_id == "fake-booking-1"
    [check] = await _queued(app)
    assert check.kind == JobKind.CHECK_BOOKING
    assert check.payload == {"booking_id": booking_id, "step": 0}
    assert check.run_at == clock.now() + BASE == booking.next_check_at
    assert check.correlation_id == CORRELATION_ID
    assert _transitions(await _status_events(app)) == [
        (BookingStatus.SUBMITTING, BookingStatus.PENDING)
    ]


def _change_price(fake: FakeTravelProvider) -> None:
    fake.offers[OFFER.id] = replace(OFFER, price=Decimal("455.50"), revision="rev-2")


def _sell_out(fake: FakeTravelProvider) -> None:
    fake.offers[OFFER.id] = replace(OFFER, available=False)


def _refuse_body(fake: FakeTravelProvider) -> None:
    fake.booking_errors[BookingOperation.CREATE] = [
        ProviderBadRequest("The request body is invalid.", FAKE_REQUEST_ID)
    ]


def _forget_offer(fake: FakeTravelProvider) -> None:
    del fake.offers[OFFER.id]


@pytest.mark.parametrize(
    ("arrange", "code"),
    [
        (_change_price, RejectionCode.OFFER_CHANGED),
        (_sell_out, RejectionCode.OFFER_UNAVAILABLE),
        (_refuse_body, RejectionCode.BAD_REQUEST),
        (_forget_offer, RejectionCode.OFFER_NOT_FOUND),
    ],
    ids=["offer-changed", "offer-unavailable", "bad-request", "offer-not-found"],
)
async def test_a_refusal_that_proves_nothing_was_created_rejects_the_booking(
    app: FastAPI,
    client: httpx.AsyncClient,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
    shared_trip: SharedTrip,
    booking_id: str,
    arrange: Any,
    code: RejectionCode,
) -> None:
    arrange(fake)

    await _run(app, fake, clock, settings)

    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus.REJECTED
    assert booking.failure_code == code
    assert booking.failure_message
    assert booking.last_provider_request_id == FAKE_REQUEST_ID
    assert booking.next_check_at is None
    assert booking.provider_booking_id is None
    assert await _queued(app) == []
    response = await client.get(
        f"/trips/{shared_trip.id}/bookings/{booking_id}",
        headers=await auth_headers(client, "viewer"),
    )
    # Rejected is reported as such, never as an unresolved outcome.
    assert response.json()["status"] == BookingStatus.REJECTED
    assert response.json()["failure_code"] == code


@pytest.mark.parametrize(
    ("error", "delay"),
    [
        # Retry-After above the backoff wins; without one the backoff applies.
        (ProviderRateLimited("Slow down.", "req-429", retry_after=7), timedelta(seconds=7)),
        (ProviderRateLimited("Slow down.", "req-429"), BASE),
        (ProviderUnavailable("Try later.", "req-503", retry_after=7), timedelta(seconds=7)),
        (ProviderUnavailable("Try later.", "req-503"), BASE),
        # Retry-After below the backoff never shortens it.
        (ProviderRateLimited("Slow down.", "req-429", retry_after=1), BASE),
    ],
    ids=["429-retry-after", "429", "503-retry-after", "503", "429-short-retry-after"],
)
async def test_429_and_503_keep_submitting_and_retry_the_same_request_later(
    app: FastAPI,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
    booking_id: str,
    error: ProviderError,
    delay: timedelta,
) -> None:
    fake.booking_errors[BookingOperation.CREATE] = [error]

    await _run(app, fake, clock, settings)

    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus.SUBMITTING
    assert booking.last_provider_request_id == error.request_id
    [retry] = await _queued(app)
    assert retry.kind == JobKind.SUBMIT_BOOKING
    assert retry.payload == {"booking_id": booking_id, "step": 1}
    assert retry.run_at == clock.now() + delay == booking.next_check_at
    assert retry.correlation_id == CORRELATION_ID
    assert await _status_events(app) == []

    # Not due yet; then due, with the provider answering this time.
    assert await _run(app, fake, clock, settings) is False
    clock.advance(delay)
    assert await _run(app, fake, clock, settings) is True

    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus.CONFIRMED
    assert booking.provider_booking_id == "fake-booking-1"
    assert booking.next_check_at is None
    first, second = fake.booking_requests
    assert first == second == booking_request(booking)
    assert len(fake.bookings) == 1


async def test_running_out_of_submit_retries_leaves_the_outcome_unknown_never_failed(
    app: FastAPI,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    migrated_database_url: str,
    booking_id: str,
) -> None:
    settings = make_settings(migrated_database_url, booking_max_checks=2)
    fake.booking_errors[BookingOperation.CREATE] = [
        ProviderRateLimited("Slow down.", "req-1", retry_after=None),
        ProviderRateLimited("Slow down.", "req-2", retry_after=None),
    ]

    await _run(app, fake, clock, settings)
    assert (await _booking(app, booking_id)).status == BookingStatus.SUBMITTING
    clock.advance(BASE)
    await _run(app, fake, clock, settings)

    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus.UNKNOWN
    assert booking.next_check_at is None
    assert await _queued(app) == []
    assert [job.status for job in await _jobs(app)] == [JobStatus.SUCCEEDED] * 2
    assert _transitions(await _status_events(app)) == [
        (BookingStatus.SUBMITTING, BookingStatus.UNKNOWN)
    ]
    assert len(fake.booking_requests) == 2
    assert fake.booking_requests[0] == fake.booking_requests[1]


@pytest.mark.parametrize(
    "error",
    [
        ProviderOutcomeUnknown("No answer.", None),
        ProviderBookingConflict("REFERENCE_CONFLICT", "Reference in use.", "req-409"),
        ProviderBookingConflict("IDEMPOTENCY_CONFLICT", "Key in use.", "req-409"),
    ],
    ids=["outcome-unknown", "reference-conflict", "idempotency-conflict"],
)
async def test_an_uncertain_answer_marks_the_booking_unknown_and_schedules_a_check(
    app: FastAPI,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
    booking_id: str,
    error: ProviderError,
) -> None:
    fake.booking_errors[BookingOperation.CREATE] = [error]

    await _run(app, fake, clock, settings)

    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus.UNKNOWN
    assert booking.provider_booking_id is None
    assert booking.failure_code is None
    [check] = await _queued(app)
    assert check.kind == JobKind.CHECK_BOOKING
    assert check.payload == {"booking_id": booking_id, "step": 0}
    assert check.run_at == clock.now() + BASE == booking.next_check_at
    assert _transitions(await _status_events(app)) == [
        (BookingStatus.SUBMITTING, BookingStatus.UNKNOWN)
    ]


async def test_unauthorized_raises_into_the_queue_and_leaves_the_booking_untouched(
    app: FastAPI,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
    booking_id: str,
) -> None:
    fake.booking_errors[BookingOperation.CREATE] = [
        ProviderUnauthorized("Bad credentials.", "req-401")
    ]
    before = await _booking(app, booking_id)

    await _run(app, fake, clock, settings)

    [job] = await _jobs(app)
    assert job.status == JobStatus.QUEUED
    assert job.run_at > clock.now()
    assert job.last_error == "ProviderUnauthorized: Bad credentials."
    after = await _booking(app, booking_id)
    assert after.status == BookingStatus.SUBMITTING
    assert (after.updated_at, after.next_check_at) == (before.updated_at, before.next_check_at)
    assert after.last_provider_request_id is None
    assert await _status_events(app) == []


async def test_a_job_that_ends_failed_never_changes_the_booking_status(
    app: FastAPI,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
    booking_id: str,
) -> None:
    fake.booking_errors[BookingOperation.CREATE] = [RuntimeError("bug")]  # type: ignore[list-item]

    await _run(app, fake, clock, settings, default_max_attempts=1)

    [job] = await _jobs(app)
    assert job.status == JobStatus.FAILED
    assert (await _booking(app, booking_id)).status == BookingStatus.SUBMITTING
    assert await _status_events(app) == []


async def test_a_run_lost_after_reaching_the_provider_is_replayed_without_a_duplicate(
    app: FastAPI,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
    booking_id: str,
) -> None:
    crashed = await claim_next(app.state.sessionmaker, clock, LEASE)
    assert crashed is not None
    # The crashed run reached the provider, then died before writing anything.
    created = await fake.create_booking(booking_request(await _booking(app, booking_id)))
    assert (await _booking(app, booking_id)).status == BookingStatus.SUBMITTING

    clock.advance(LEASE + timedelta(seconds=1))
    assert await _run(app, fake, clock, settings) is True

    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus.CONFIRMED
    assert booking.provider_booking_id == created.id
    assert list(fake.bookings) == [created.id]
    first, replay = fake.booking_requests
    assert first == replay
    [job] = await _jobs(app)
    assert (job.status, job.attempts) == (JobStatus.SUCCEEDED, 2)


@pytest.mark.parametrize(
    "status", [BookingStatus.CONFIRMED, BookingStatus.UNKNOWN, BookingStatus.REJECTED]
)
async def test_a_submit_job_for_a_booking_past_submission_sends_nothing(
    app: FastAPI,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    item_id: str,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
    status: BookingStatus,
) -> None:
    booking_id = await _queue_submission(db_session, shared_trip.id, item_id, clock, status)
    before = await _booking(app, booking_id)

    assert await _run(app, fake, clock, settings) is True

    assert fake.booking_requests == []
    after = await _booking(app, booking_id)
    assert (after.status, after.updated_at) == (before.status, before.updated_at)
    [job] = await _jobs(app)
    assert job.status == JobStatus.SUCCEEDED
    assert await _status_events(app) == []


async def test_a_result_that_arrives_after_another_run_moved_the_booking_is_ignored(
    app: FastAPI,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
    booking_id: str,
) -> None:
    # Left alone, this result would make the booking pending and schedule a check.
    fake.booking_outcome = ProviderBookingStatus.PENDING
    create = fake.create_booking

    async def confirmed_meanwhile(request: BookingRequest) -> ProviderBooking:
        async with app.state.sessionmaker() as other:
            await other.execute(
                update(Booking)
                .where(Booking.id == uuid.UUID(booking_id))
                .values(status=BookingStatus.CONFIRMED, provider_booking_id="newer-run")
            )
            await other.commit()
        return await create(request)

    fake.create_booking = confirmed_meanwhile  # type: ignore[method-assign]

    await _run(app, fake, clock, settings)

    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus.CONFIRMED
    assert booking.provider_booking_id == "newer-run"
    assert await _queued(app) == []
    assert await _status_events(app) == []
    [job] = await _jobs(app)
    assert job.status == JobStatus.SUCCEEDED


def test_the_production_registry_handles_booking_submission_and_checks(
    settings: Settings, clock: FrozenClock
) -> None:
    registry = build_registry(settings, FakeTravelProvider(), clock)

    assert set(registry) == {
        JobKind.SUBMIT_BOOKING,
        JobKind.CHECK_BOOKING,
        JobKind.GENERATE_DOCUMENT,
    }


@pytest.mark.parametrize("crash", [False, True], ids=["stopped", "crashed"])
async def test_the_worker_process_builds_the_provider_and_always_closes_it(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, crash: bool
) -> None:
    provider = FakeTravelProvider()
    closed: list[bool] = []
    registries: list[Any] = []

    async def close() -> None:
        closed.append(True)

    async def run_worker(*args: Any, **kwargs: Any) -> None:
        registries.append(args[1])
        assert closed == []
        if crash:
            raise RuntimeError("worker loop died")

    monkeypatch.setattr(worker, "Settings", lambda: settings)
    monkeypatch.setattr(worker, "configure_logging", lambda _: None)
    monkeypatch.setattr(worker, "build_travel_provider", lambda _: (provider, close))
    monkeypatch.setattr(worker, "run_worker", run_worker)
    loop = asyncio.get_running_loop()
    try:
        if crash:
            with pytest.raises(RuntimeError):
                await worker.main()
        else:
            await worker.main()
    finally:
        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(signum)

    assert closed == [True]
    [registry] = registries
    assert registry[JobKind.SUBMIT_BOOKING].handler.keywords["provider"] is provider


async def test_provider_calls_are_logged_under_the_jobs_correlation_id(
    app: FastAPI,
    clock: FrozenClock,
    settings: Settings,
    booking_id: str,
) -> None:
    base_url = "http://provider.test/v1"
    with respx.mock(base_url=base_url) as router:
        router.post("/bookings").respond(
            409,
            json={"code": "OFFER_CHANGED", "message": "Price changed.", "requestId": "req-123"},
        )
        async with httpx.AsyncClient(base_url=base_url) as http_client:
            with structlog.testing.capture_logs(
                processors=[structlog.contextvars.merge_contextvars]
            ) as logs:
                await _run(app, HttpTravelProvider(http_client), clock, settings)

    [call] = [entry for entry in logs if entry["event"] == "provider_call"]
    assert call["correlation_id"] == CORRELATION_ID
    assert call["provider_request_id"] == "req-123"
    [job] = await _jobs(app)
    assert call["job_id"] == str(job.id)
    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus.REJECTED
    assert booking.failure_code == RejectionCode.OFFER_CHANGED
    assert booking.last_provider_request_id == "req-123"
