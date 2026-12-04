"""Booking job handlers. Each run is one step: load the booking, release the connection, ask
the provider, then lock the booking and apply what the provider proved, together with the
follow-up job that continues the chain. The worker commits these writes with the job's
completion, so a run that loses its lease leaves nothing behind and is simply run again."""

import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bookings.constants import (
    TERMINAL_STATUSES,
    BookingOutcome,
    BookingStatus,
    RejectionCode,
)
from app.bookings.models import Booking
from app.bookings.transitions import next_status
from app.core.clock import Clock
from app.core.config import Settings
from app.jobs.constants import JobKind
from app.jobs.service import ClaimedJob, enqueue_job
from app.provider.interface import (
    BookingRequest,
    ProviderBadRequest,
    ProviderBooking,
    ProviderBookingConflict,
    ProviderBookingStatus,
    ProviderError,
    ProviderNotFound,
    ProviderOfferChanged,
    ProviderOfferUnavailable,
    ProviderOutcomeUnknown,
    ProviderRateLimited,
    ProviderTimeout,
    ProviderUnavailable,
    TravelProvider,
)
from app.trips.constants import TripEventKind
from app.trips.service import record_trip_event

logger = structlog.get_logger(__name__)

_PROVIDER_OUTCOME = {
    ProviderBookingStatus.PENDING: BookingOutcome.PROVIDER_PENDING,
    ProviderBookingStatus.CONFIRMED: BookingOutcome.PROVIDER_CONFIRMED,
    ProviderBookingStatus.FAILED: BookingOutcome.PROVIDER_FAILED,
}


@dataclass(frozen=True)
class FollowUp:
    kind: JobKind
    step: int
    run_at: datetime


@dataclass(frozen=True)
class StepResult:
    """What one provider interaction proved, and the job that continues the chain."""

    outcome: BookingOutcome
    provider_booking: ProviderBooking | None = None
    failure_code: str | None = None
    failure_message: str | None = None
    request_id: str | None = None
    follow_up: FollowUp | None = None


def booking_backoff(step: int, settings: Settings) -> timedelta:
    """Deterministic: one follow-up job exists per booking at a time, so jitter buys nothing."""
    return timedelta(
        seconds=min(settings.booking_poll_max_seconds, settings.booking_poll_base_seconds * 2**step)
    )


def booking_request(booking: Booking) -> BookingRequest:
    """The one request ever sent for this booking, built only from what was stored with the
    intent, so every retry and replay carries the same key and body."""
    return BookingRequest(
        client_reference=booking.client_reference,
        idempotency_key=booking.idempotency_key,
        offer_id=booking.offer_id,
        expected_revision=booking.accepted_revision,
        expected_price=booking.accepted_price,
    )


async def submit_booking(
    session: AsyncSession,
    job: ClaimedJob,
    *,
    provider: TravelProvider,
    clock: Clock,
    settings: Settings,
) -> None:
    booking_id = uuid.UUID(job.payload["booking_id"])
    step = int(job.payload["step"])
    booking = await session.get(Booking, booking_id, populate_existing=True)
    # A duplicate or stale run finds the booking already past submission and sends nothing.
    if booking is None or booking.status != BookingStatus.SUBMITTING:
        logger.info("booking_job_skipped", booking_id=str(booking_id))
        return
    request = booking_request(booking)
    # Nothing is written before the provider answers; give the connection back meanwhile.
    await session.rollback()
    result = await _submit(provider, request, step, clock=clock, settings=settings)
    await apply_step(session, job, booking_id, BookingStatus.SUBMITTING, result, clock=clock)


async def _submit(
    provider: TravelProvider,
    request: BookingRequest,
    step: int,
    *,
    clock: Clock,
    settings: Settings,
) -> StepResult:
    """Unauthorized and unexpected errors propagate: the queue retries the job and the
    booking stays untouched."""
    try:
        created = await provider.create_booking(request)
    except ProviderOfferChanged as exc:
        return _rejected(RejectionCode.OFFER_CHANGED, exc)
    except ProviderOfferUnavailable as exc:
        return _rejected(RejectionCode.OFFER_UNAVAILABLE, exc)
    except ProviderBadRequest as exc:
        return _rejected(RejectionCode.BAD_REQUEST, exc)
    except ProviderNotFound as exc:
        return _rejected(RejectionCode.OFFER_NOT_FOUND, exc)
    except (ProviderRateLimited, ProviderUnavailable) as exc:
        if step + 1 >= settings.booking_max_checks:
            # An earlier run lost to a crash may have reached the provider, so running out
            # of retries leaves the outcome unknown, never failed.
            return StepResult(BookingOutcome.UNCERTAIN, request_id=exc.request_id)
        delay = max(timedelta(seconds=exc.retry_after or 0), booking_backoff(step, settings))
        return StepResult(
            BookingOutcome.RETRY_LATER,
            request_id=exc.request_id,
            follow_up=FollowUp(JobKind.SUBMIT_BOOKING, step + 1, clock.now() + delay),
        )
    except (ProviderOutcomeUnknown, ProviderBookingConflict) as exc:
        return StepResult(
            BookingOutcome.UNCERTAIN,
            request_id=exc.request_id,
            follow_up=_first_check(clock, settings),
        )
    adopted = _adopted(created)
    if created.status == ProviderBookingStatus.PENDING:
        return replace(adopted, follow_up=_first_check(clock, settings))
    return adopted


def _adopted(found: ProviderBooking) -> StepResult:
    return StepResult(
        _PROVIDER_OUTCOME[found.status],
        provider_booking=found,
        failure_code=found.failure_code,
        failure_message=found.failure_message,
    )


def _rejected(code: RejectionCode, exc: ProviderError) -> StepResult:
    return StepResult(
        BookingOutcome.REJECTED,
        failure_code=code,
        failure_message=exc.message,
        request_id=exc.request_id,
    )


def _first_check(clock: Clock, settings: Settings) -> FollowUp:
    return FollowUp(JobKind.CHECK_BOOKING, 0, clock.now() + booking_backoff(0, settings))


_CHECKABLE = frozenset({BookingStatus.UNKNOWN, BookingStatus.PENDING})


async def check_booking(
    session: AsyncSession,
    job: ClaimedJob,
    *,
    provider: TravelProvider,
    clock: Clock,
    settings: Settings,
) -> None:
    """Asks the provider what happened to an `unknown` booking, or whether a `pending` one has
    settled, and schedules the next check while it stays unresolved. Running out of checks
    keeps the status: without provider evidence, uncertainty is never turned into an outcome."""
    booking_id = uuid.UUID(job.payload["booking_id"])
    step = int(job.payload["step"])
    booking = await session.get(Booking, booking_id, populate_existing=True)
    # Submission owns a `submitting` booking; a terminal one is settled for good.
    if booking is None or booking.status not in _CHECKABLE:
        logger.info("booking_job_skipped", booking_id=str(booking_id))
        return
    seen = BookingStatus(booking.status)
    request = booking_request(booking)
    provider_booking_id = booking.provider_booking_id
    await session.rollback()
    result, retry_after = await _check(provider, request, provider_booking_id)
    if step + 1 < settings.booking_max_checks:
        delay = max(timedelta(seconds=retry_after or 0), booking_backoff(step + 1, settings))
        result = replace(
            result, follow_up=FollowUp(JobKind.CHECK_BOOKING, step + 1, clock.now() + delay)
        )
    await apply_step(session, job, booking_id, seen, result, clock=clock)


async def _check(
    provider: TravelProvider, request: BookingRequest, provider_booking_id: str | None
) -> tuple[StepResult, int | None]:
    """Returns what the provider proved and, when it asked for it, how long to wait."""
    try:
        if provider_booking_id is not None:
            return _adopted(await provider.get_booking(provider_booking_id)), None
        try:
            return _adopted(await provider.get_booking_by_reference(request.client_reference)), None
        except ProviderNotFound:
            pass
        # A 404 by reference is not proof that nothing exists. The provider resolves the key
        # before the terms, so replaying the stored request returns the booking if it exists
        # and otherwise creates it now; a terms error then proves nothing was ever created.
        try:
            return _adopted(await provider.create_booking(request)), None
        except ProviderOfferChanged as exc:
            return _rejected(RejectionCode.OFFER_CHANGED, exc), None
        except ProviderOfferUnavailable as exc:
            return _rejected(RejectionCode.OFFER_UNAVAILABLE, exc), None
        except ProviderBadRequest as exc:
            return _rejected(RejectionCode.BAD_REQUEST, exc), None
        except ProviderNotFound as exc:
            return _rejected(RejectionCode.OFFER_NOT_FOUND, exc), None
    except (ProviderRateLimited, ProviderUnavailable) as exc:
        return StepResult(BookingOutcome.UNCERTAIN, request_id=exc.request_id), exc.retry_after
    except (
        ProviderTimeout,
        ProviderBadRequest,
        ProviderNotFound,
        ProviderOutcomeUnknown,
        ProviderBookingConflict,
    ) as exc:
        return StepResult(BookingOutcome.UNCERTAIN, request_id=exc.request_id), None


async def apply_step(
    session: AsyncSession,
    job: ClaimedJob,
    booking_id: uuid.UUID,
    seen: BookingStatus,
    result: StepResult,
    *,
    clock: Clock,
) -> None:
    """Applies a step's result under the booking's row lock, only if the booking still has
    the status the step started from; otherwise another run already moved it and this
    result is stale. Never touches the accepted terms."""
    booking = (
        await session.execute(
            select(Booking)
            .where(Booking.id == booking_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if result.request_id is not None:
        booking.last_provider_request_id = result.request_id
    if booking.status != seen:
        logger.info(
            "booking_transition_ignored",
            booking_id=str(booking_id),
            status=booking.status,
            expected_status=seen,
            outcome=result.outcome,
        )
        return
    target = next_status(seen, result.outcome)
    follow_up = None if target in TERMINAL_STATUSES else result.follow_up
    if result.provider_booking is not None:
        booking.provider_booking_id = result.provider_booking.id
    if target in (BookingStatus.FAILED, BookingStatus.REJECTED):
        booking.failure_code = result.failure_code
        booking.failure_message = result.failure_message
    booking.status = target
    # Null means nothing is scheduled, which is when "Check again" is offered.
    booking.next_check_at = follow_up.run_at if follow_up else None
    booking.updated_at = clock.now()
    if follow_up is not None:
        await enqueue_job(
            session,
            follow_up.kind,
            {"booking_id": str(booking_id), "step": follow_up.step},
            clock=clock,
            run_at=follow_up.run_at,
            correlation_id=job.correlation_id,
        )
    if target != seen:
        await record_trip_event(
            session,
            trip_id=booking.trip_id,
            kind=TripEventKind.BOOKING_STATUS_CHANGED,
            actor_id=None,
            payload={
                "booking_id": str(booking_id),
                "item_id": str(booking.itinerary_item_id) if booking.itinerary_item_id else None,
                "from": seen,
                "to": target,
            },
            clock=clock,
        )
    logger.info("booking_step_applied", booking_id=str(booking_id), status=target)
