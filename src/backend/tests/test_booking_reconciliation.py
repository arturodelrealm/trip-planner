"""check_booking reconciles an `unknown` booking by reference, replays the stored request when
the reference is not found, polls a `pending` booking until it settles, keeps uncertainty when
its checks run out, and "check again" restarts the checks on request."""

import uuid
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.bookings.constants import BookingStatus, RejectionCode
from app.bookings.handlers import booking_request
from app.bookings.models import Booking
from app.core.config import Settings
from app.core.errors import ErrorCode
from app.jobs.constants import JobKind, JobStatus
from app.jobs.models import Job
from app.jobs.registry import build_registry
from app.jobs.service import enqueue_job
from app.jobs.worker import run_once
from app.provider.interface import (
    Category,
    ProviderBookingStatus,
    ProviderError,
    ProviderOutcomeUnknown,
    ProviderTimeout,
    ProviderUnavailable,
    SearchQuery,
)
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

CORRELATION_ID = "req-check-3"

_QUERY = SearchQuery(
    category=Category.ACTIVITY,
    destination="Lisbon",
    starts_on=date(2030, 6, 11),
    ends_on=date(2030, 6, 11),
    travelers=3,
)
OFFER = make_offer(_QUERY, offer_id="tour")


def _backoff(step: int) -> timedelta:
    """Default booking backoff: 5 s doubling per step, capped at 300 s."""
    return timedelta(seconds=min(300, 5 * 2**step))


@pytest.fixture
def fake() -> FakeTravelProvider:
    return FakeTravelProvider(offers={OFFER.id: OFFER})


@pytest.fixture
def settings(migrated_database_url: str) -> Settings:
    return make_settings(migrated_database_url)


@pytest.fixture
async def item_id(db_session: AsyncSession, shared_trip: SharedTrip, clock: FrozenClock) -> str:
    return await insert_item(db_session, shared_trip.id, OFFER, clock.now())


async def _booking_in(
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    item_id: str,
    clock: FrozenClock,
    status: BookingStatus,
    *,
    provider_booking_id: str | None = None,
    check: bool = True,
) -> str:
    """A booking in `status` and, unless `check` is false, its first queued check."""
    booking_id = await insert_booking(
        db_session, shared_trip.id, item_id, OFFER, status, clock.now()
    )
    await db_session.execute(
        update(Booking)
        .where(Booking.id == uuid.UUID(booking_id))
        .values(provider_booking_id=provider_booking_id, correlation_id=CORRELATION_ID)
    )
    if check:
        await enqueue_job(
            db_session,
            JobKind.CHECK_BOOKING,
            {"booking_id": booking_id, "step": 0},
            clock=clock,
            correlation_id=CORRELATION_ID,
        )
    await db_session.commit()
    return booking_id


async def _run(
    app: FastAPI,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
    **options: Any,
) -> bool:
    registry = build_registry(settings, fake, clock)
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


async def _create_at_provider(fake: FakeTravelProvider, app: FastAPI, booking_id: str) -> str:
    """The provider already holds this booking, as after a lost response."""
    created = await fake.create_booking(booking_request(await _booking(app, booking_id)))
    fake.booking_requests.clear()
    return created.id


async def test_an_unknown_booking_found_by_reference_adopts_the_provider_status(
    app: FastAPI,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    item_id: str,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
) -> None:
    booking_id = await _booking_in(db_session, shared_trip, item_id, clock, BookingStatus.UNKNOWN)
    provider_id = await _create_at_provider(fake, app, booking_id)

    assert await _run(app, fake, clock, settings) is True

    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus.CONFIRMED
    assert booking.provider_booking_id == provider_id
    assert booking.next_check_at is None
    assert fake.booking_requests == []  # found by reference, so nothing was replayed
    assert await _queued(app) == []


@pytest.mark.parametrize(
    ("settled", "failure"),
    [
        (ProviderBookingStatus.CONFIRMED, None),
        (ProviderBookingStatus.FAILED, (SUPPLIER_DECLINED, "The supplier declined.")),
    ],
)
async def test_a_pending_booking_is_polled_until_the_provider_settles_it(
    app: FastAPI,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    item_id: str,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
    settled: ProviderBookingStatus,
    failure: tuple[str, str] | None,
) -> None:
    fake.booking_outcome = ProviderBookingStatus.PENDING
    booking_id = await _booking_in(
        db_session, shared_trip, item_id, clock, BookingStatus.PENDING, check=False
    )
    provider_id = await _create_at_provider(fake, app, booking_id)
    await db_session.execute(
        update(Booking)
        .where(Booking.id == uuid.UUID(booking_id))
        .values(provider_booking_id=provider_id)
    )
    await enqueue_job(
        db_session, JobKind.CHECK_BOOKING, {"booking_id": booking_id, "step": 0}, clock=clock
    )
    await db_session.commit()

    await _run(app, fake, clock, settings)

    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus.PENDING
    [poll] = await _queued(app)
    assert poll.kind == JobKind.CHECK_BOOKING
    assert poll.payload == {"booking_id": booking_id, "step": 1}
    assert poll.run_at == clock.now() + _backoff(1) == booking.next_check_at

    # A poll that gets no answer keeps the booking pending and polls again later.
    fake.booking_errors[BookingOperation.GET] = [ProviderTimeout("Slow.", FAKE_REQUEST_ID)]
    clock.advance(_backoff(1))
    await _run(app, fake, clock, settings)
    assert (await _booking(app, booking_id)).status == BookingStatus.PENDING
    [poll] = await _queued(app)
    assert poll.payload["step"] == 2

    fake.set_booking_status(
        provider_id,
        settled,
        failure_code=failure[0] if failure else None,
        failure_message=failure[1] if failure else None,
    )
    clock.advance(_backoff(2))
    await _run(app, fake, clock, settings)

    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus(settled)
    assert (booking.failure_code, booking.failure_message) == (failure or (None, None))
    assert booking.next_check_at is None
    assert await _queued(app) == []
    assert fake.booking_requests == []


async def test_a_reference_not_found_is_replayed_and_returns_the_existing_booking(
    app: FastAPI,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    item_id: str,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
) -> None:
    booking_id = await _booking_in(db_session, shared_trip, item_id, clock, BookingStatus.UNKNOWN)
    submitted = booking_request(await _booking(app, booking_id))
    provider_id = await _create_at_provider(fake, app, booking_id)
    # The booking exists but the provider does not show it by reference yet.
    fake.hidden_references.add(submitted.client_reference)

    await _run(app, fake, clock, settings)

    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus.CONFIRMED
    assert booking.provider_booking_id == provider_id
    assert fake.booking_requests == [submitted]  # same key and identical body
    assert list(fake.bookings) == [provider_id]


async def test_a_reference_not_found_is_replayed_and_creates_the_booking_when_terms_hold(
    app: FastAPI,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    item_id: str,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
) -> None:
    booking_id = await _booking_in(db_session, shared_trip, item_id, clock, BookingStatus.UNKNOWN)

    await _run(app, fake, clock, settings)

    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus.CONFIRMED
    assert list(fake.bookings) == [booking.provider_booking_id]
    assert fake.booking_requests == [booking_request(booking)]


async def test_a_replay_refused_on_terms_proves_nothing_exists_and_rejects(
    app: FastAPI,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    item_id: str,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
) -> None:
    booking_id = await _booking_in(db_session, shared_trip, item_id, clock, BookingStatus.UNKNOWN)
    fake.offers[OFFER.id] = replace(OFFER, price=Decimal("455.50"), revision="rev-2")

    await _run(app, fake, clock, settings)

    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus.REJECTED
    assert booking.failure_code == RejectionCode.OFFER_CHANGED
    assert booking.next_check_at is None
    assert fake.bookings == {}
    assert await _queued(app) == []
    # The accepted terms stay what the user accepted.
    assert booking.accepted_price == OFFER.price


@pytest.mark.parametrize(
    "error",
    [
        ProviderUnavailable("Down.", FAKE_REQUEST_ID, retry_after=30),
        ProviderOutcomeUnknown("No answer.", FAKE_REQUEST_ID),
    ],
    ids=["unavailable", "outcome-unknown"],
)
async def test_a_replay_without_an_answer_keeps_unknown_and_checks_again(
    app: FastAPI,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    item_id: str,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
    error: ProviderError,
) -> None:
    booking_id = await _booking_in(db_session, shared_trip, item_id, clock, BookingStatus.UNKNOWN)
    fake.booking_errors[BookingOperation.CREATE] = [error]

    await _run(app, fake, clock, settings)

    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus.UNKNOWN
    [check] = await _queued(app)
    expected_delay = max(timedelta(seconds=getattr(error, "retry_after", 0) or 0), _backoff(1))
    assert check.run_at == clock.now() + expected_delay == booking.next_check_at
    assert booking.last_provider_request_id == FAKE_REQUEST_ID


async def test_a_stale_check_never_moves_a_settled_booking(
    app: FastAPI,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    item_id: str,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
) -> None:
    booking_id = await _booking_in(db_session, shared_trip, item_id, clock, BookingStatus.UNKNOWN)
    await enqueue_job(
        db_session, JobKind.CHECK_BOOKING, {"booking_id": booking_id, "step": 0}, clock=clock
    )
    await db_session.commit()
    await _create_at_provider(fake, app, booking_id)

    await _run(app, fake, clock, settings)
    assert (await _booking(app, booking_id)).status == BookingStatus.CONFIRMED
    fake.booking_errors[BookingOperation.GET_BY_REFERENCE] = [ProviderTimeout("Slow.")]
    await _run(app, fake, clock, settings)

    assert (await _booking(app, booking_id)).status == BookingStatus.CONFIRMED
    assert await _queued(app) == []
    assert all(job.status == JobStatus.SUCCEEDED for job in await _jobs(app))


@pytest.mark.parametrize(
    "status", [BookingStatus.REJECTED, BookingStatus.FAILED, BookingStatus.SUBMITTING]
)
async def test_a_check_for_a_booking_it_does_not_own_calls_nothing(
    app: FastAPI,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    item_id: str,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
    status: BookingStatus,
) -> None:
    fake.booking_errors[BookingOperation.GET_BY_REFERENCE] = [ProviderTimeout("Called.")]
    booking_id = await _booking_in(db_session, shared_trip, item_id, clock, status)

    await _run(app, fake, clock, settings)

    assert (await _booking(app, booking_id)).status == status
    assert fake.booking_errors[BookingOperation.GET_BY_REFERENCE]  # never consumed
    assert fake.booking_requests == []


async def _exhaust(
    app: FastAPI,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    item_id: str,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
) -> str:
    """Runs every allowed check against an unreachable provider."""
    booking_id = await _booking_in(db_session, shared_trip, item_id, clock, BookingStatus.UNKNOWN)
    down = ProviderUnavailable("Down.", FAKE_REQUEST_ID)
    fake.booking_errors[BookingOperation.GET_BY_REFERENCE] = [down] * settings.booking_max_checks
    for _ in range(settings.booking_max_checks):
        assert await _run(app, fake, clock, settings) is True
        assert (await _booking(app, booking_id)).status == BookingStatus.UNKNOWN
        clock.advance(timedelta(seconds=settings.booking_poll_max_seconds))
    return booking_id


async def test_running_out_of_checks_keeps_unknown_and_schedules_nothing(
    app: FastAPI,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    item_id: str,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    migrated_database_url: str,
) -> None:
    settings = make_settings(migrated_database_url, booking_max_checks=2)

    booking_id = await _exhaust(app, db_session, shared_trip, item_id, fake, clock, settings)

    booking = await _booking(app, booking_id)
    assert booking.status == BookingStatus.UNKNOWN
    assert booking.next_check_at is None
    assert await _queued(app) == []
    jobs = await _jobs(app)
    assert len(jobs) == 2
    assert all(job.status == JobStatus.SUCCEEDED for job in jobs)


async def test_a_check_job_the_queue_gives_up_on_leaves_the_booking_unknown(
    app: FastAPI,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    item_id: str,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
) -> None:
    booking_id = await _booking_in(db_session, shared_trip, item_id, clock, BookingStatus.UNKNOWN)
    fake.booking_errors[BookingOperation.GET_BY_REFERENCE] = [RuntimeError("bug")]  # type: ignore[list-item]

    await _run(app, fake, clock, settings, default_max_attempts=1)

    [job] = await _jobs(app)
    assert job.status == JobStatus.FAILED
    assert (await _booking(app, booking_id)).status == BookingStatus.UNKNOWN


async def test_check_again_restarts_the_checks_of_an_exhausted_booking(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    item_id: str,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    migrated_database_url: str,
) -> None:
    settings = make_settings(migrated_database_url, booking_max_checks=2)
    booking_id = await _exhaust(app, db_session, shared_trip, item_id, fake, clock, settings)
    await _create_at_provider(fake, app, booking_id)
    editor = await auth_headers(client, "editor")
    path = f"/trips/{shared_trip.id}/bookings/{booking_id}/check"

    response = await client.post(path, headers=editor)

    assert response.status_code == 202
    assert response.json()["status"] == BookingStatus.UNKNOWN
    [check] = await _queued(app)
    assert check.payload == {"booking_id": booking_id, "step": 0}
    assert check.correlation_id == CORRELATION_ID
    assert (await _booking(app, booking_id)).next_check_at == clock.now()

    again = await client.post(path, headers=editor)
    assert again.status_code == 409
    assert again.json()["code"] == ErrorCode.BOOKING_CHECK_NOT_ALLOWED

    await _run(app, fake, clock, settings)
    assert (await _booking(app, booking_id)).status == BookingStatus.CONFIRMED


@pytest.mark.parametrize(
    "status",
    [BookingStatus.CONFIRMED, BookingStatus.REJECTED, BookingStatus.FAILED],
)
async def test_check_again_is_refused_for_a_settled_booking(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    item_id: str,
    clock: FrozenClock,
    status: BookingStatus,
) -> None:
    booking_id = await _booking_in(db_session, shared_trip, item_id, clock, status, check=False)

    response = await client.post(
        f"/trips/{shared_trip.id}/bookings/{booking_id}/check",
        headers=await auth_headers(client, "editor"),
    )

    assert response.status_code == 409
    assert response.json()["code"] == ErrorCode.BOOKING_CHECK_NOT_ALLOWED
    assert await _queued(app) == []


async def test_check_again_for_a_booking_outside_the_trip_is_not_found(
    client: httpx.AsyncClient, shared_trip: SharedTrip
) -> None:
    response = await client.post(
        f"/trips/{shared_trip.id}/bookings/{uuid.uuid4()}/check",
        headers=await auth_headers(client, "editor"),
    )

    assert response.status_code == 404
    assert response.json()["code"] == ErrorCode.BOOKING_NOT_FOUND


@pytest.mark.parametrize("status", [BookingStatus.SUBMITTING, BookingStatus.UNKNOWN])
async def test_check_again_is_refused_while_a_job_still_works_on_the_booking(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    item_id: str,
    clock: FrozenClock,
    status: BookingStatus,
) -> None:
    booking_id = await _booking_in(db_session, shared_trip, item_id, clock, status)

    response = await client.post(
        f"/trips/{shared_trip.id}/bookings/{booking_id}/check",
        headers=await auth_headers(client, "editor"),
    )

    assert response.status_code == 409
    assert response.json()["code"] == ErrorCode.BOOKING_CHECK_NOT_ALLOWED
    assert len(await _queued(app)) == 1


@pytest.mark.parametrize("status", [BookingStatus.SUBMITTING, BookingStatus.UNKNOWN])
async def test_check_again_recovers_a_booking_whose_job_the_queue_gave_up_on(
    app: FastAPI,
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    item_id: str,
    fake: FakeTravelProvider,
    clock: FrozenClock,
    settings: Settings,
    status: BookingStatus,
) -> None:
    booking_id = await _booking_in(db_session, shared_trip, item_id, clock, status, check=False)
    kind = JobKind.SUBMIT_BOOKING if status == BookingStatus.SUBMITTING else JobKind.CHECK_BOOKING
    await enqueue_job(db_session, kind, {"booking_id": booking_id, "step": 0}, clock=clock)
    await db_session.execute(
        update(Booking).where(Booking.id == uuid.UUID(booking_id)).values(next_check_at=clock.now())
    )
    await db_session.commit()
    operation = (
        BookingOperation.CREATE
        if status == BookingStatus.SUBMITTING
        else BookingOperation.GET_BY_REFERENCE
    )
    fake.booking_errors[operation] = [RuntimeError("bug")]  # type: ignore[list-item]
    await _run(app, fake, clock, settings, default_max_attempts=1)
    [dead] = await _jobs(app)
    assert dead.status == JobStatus.FAILED
    stuck = await _booking(app, booking_id)
    assert (stuck.status, stuck.next_check_at) == (status, clock.now())

    response = await client.post(
        f"/trips/{shared_trip.id}/bookings/{booking_id}/check",
        headers=await auth_headers(client, "editor"),
    )

    assert response.status_code == 202, response.text
    # A submission nobody finishes may still have reached the provider: it is unknown now.
    assert response.json()["status"] == BookingStatus.UNKNOWN
    [check] = await _queued(app)
    assert (check.kind, check.payload["step"]) == (JobKind.CHECK_BOOKING, 0)
    await _run(app, fake, clock, settings)
    assert (await _booking(app, booking_id)).status == BookingStatus.CONFIRMED
