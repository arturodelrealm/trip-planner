"""Booking write use cases; each function owns its transaction."""

import uuid

from fastapi import status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.bookings.constants import TERMINAL_STATUSES, BookingOutcome, BookingStatus
from app.bookings.models import Booking
from app.bookings.queries import (
    get_trip_booking,
    get_trip_item,
    has_active_booking,
    item_not_found,
)
from app.bookings.schemas import BookingCreate
from app.bookings.transitions import next_status
from app.core.clock import Clock
from app.core.db import constraint_name
from app.core.errors import AppError, ErrorCode, field_error
from app.core.money import CENT
from app.core.request_context import current_correlation_id
from app.itinerary.models import ItineraryItem
from app.jobs.constants import JobKind, JobStatus
from app.jobs.models import Job
from app.jobs.service import enqueue_job
from app.provider.interface import TravelProvider
from app.provider.offers import current_offer
from app.provider.snapshot import dump_offer
from app.trips.constants import TripEventKind
from app.trips.service import record_trip_event

_UNIQUE_INTENT = "uq_bookings_trip_id_intent_id"
_UNIQUE_ACTIVE_BOOKING = "uq_bookings_itinerary_item_id_active"


async def request_booking(
    session: AsyncSession,
    *,
    trip_id: uuid.UUID,
    actor_id: uuid.UUID,
    data: BookingCreate,
    provider: TravelProvider,
    clock: Clock,
) -> tuple[Booking, bool]:
    """Records the user's booking intent at the provider's current terms and queues its
    submission. Returns the booking and whether this request created it.

    The intent and its submission job commit together, before anything is sent to the
    provider: `POST /bookings` is called only by the job, with the key stored here."""
    existing = await _existing_intent(session, trip_id, data)
    if existing is not None:
        return existing, False
    item = await get_trip_item(session, trip_id, data.item_id)
    if item.offer_id != data.offer_id:
        raise field_error("body.offer_id", "This is not the offer of the itinerary item.")
    if await has_active_booking(session, item.id):
        raise _item_has_active_booking()

    # Give the connection back to the pool before waiting on the provider; nothing is
    # locked or written until the provider has answered.
    await session.rollback()
    offer = await current_offer(
        provider,
        data.offer_id,
        unavailable_message="The provider could not confirm this option's current terms, so "
        "nothing was booked. Try again shortly.",
    )
    if not offer.available:
        raise AppError(
            ErrorCode.OFFER_UNAVAILABLE,
            "This option is no longer available, so nothing was booked.",
            status.HTTP_409_CONFLICT,
        )
    if offer.revision != data.revision or offer.price != data.price:
        raise AppError(
            ErrorCode.OFFER_CHANGED,
            "The terms changed since you reviewed them, so nothing was booked. Review the "
            "current terms and book again.",
            status.HTTP_409_CONFLICT,
            details={
                "current": {
                    "price": str(offer.price.quantize(CENT)),
                    "revision": offer.revision,
                    "available": offer.available,
                    "valid_until": offer.valid_until,
                }
            },
        )

    # The item lock serializes this request with a concurrent booking request or removal of
    # the same item, so both checks below see every committed booking.
    locked = await session.scalar(
        select(ItineraryItem.id)
        .where(ItineraryItem.id == data.item_id, ItineraryItem.trip_id == trip_id)
        .with_for_update()
    )
    if locked is None:
        raise item_not_found()
    existing = await _existing_intent(session, trip_id, data)
    if existing is not None:
        return existing, False
    if await has_active_booking(session, data.item_id):
        raise _item_has_active_booking()

    now = clock.now()
    correlation_id = current_correlation_id()
    booking = Booking(
        id=uuid.uuid4(),
        trip_id=trip_id,
        itinerary_item_id=data.item_id,
        intent_id=data.intent_id,
        offer_id=offer.id,
        client_reference=str(uuid.uuid4()),
        idempotency_key=str(uuid.uuid4()),
        accepted_offer=dump_offer(offer),
        accepted_price=offer.price,
        accepted_revision=offer.revision,
        status=BookingStatus.SUBMITTING,
        correlation_id=correlation_id,
        next_check_at=now,
        created_at=now,
        updated_at=now,
    )
    session.add(booking)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        name = constraint_name(exc)
        if name == _UNIQUE_ACTIVE_BOOKING:
            raise _item_has_active_booking() from exc
        if name != _UNIQUE_INTENT:
            raise
        # Another request with this intent committed first; answer as for a repeated one.
        winner = await _existing_intent(session, trip_id, data)
        if winner is None:
            raise
        return winner, False
    await enqueue_job(
        session,
        JobKind.SUBMIT_BOOKING,
        {"booking_id": str(booking.id), "step": 0},
        clock=clock,
        run_at=now,
        correlation_id=correlation_id,
    )
    await record_trip_event(
        session,
        trip_id=trip_id,
        kind=TripEventKind.BOOKING_REQUESTED,
        actor_id=actor_id,
        payload={
            "booking_id": str(booking.id),
            "item_id": str(data.item_id),
            "offer_id": offer.id,
            "title": offer.title,
            "price": str(offer.price.quantize(CENT)),
        },
        clock=clock,
    )
    await session.commit()
    return booking, True


async def check_booking_again(
    session: AsyncSession,
    *,
    trip_id: uuid.UUID,
    booking_id: uuid.UUID,
    actor_id: uuid.UUID,
    clock: Clock,
) -> Booking:
    """Queues a new reconciliation for an unresolved booking that no job is working on:
    its automatic checks ran out, or the queue gave up on its job."""
    await get_trip_booking(session, trip_id, booking_id)
    booking = (
        await session.execute(
            select(Booking)
            .where(Booking.id == booking_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if booking.status in TERMINAL_STATUSES or await _has_live_job(session, booking.id):
        raise AppError(
            ErrorCode.BOOKING_CHECK_NOT_ALLOWED,
            "This booking is already settled or a check is already scheduled.",
            status.HTTP_409_CONFLICT,
        )
    now = clock.now()
    if booking.status == BookingStatus.SUBMITTING:
        # Its submission chain is gone, and an earlier attempt may have reached the provider.
        booking.status = next_status(BookingStatus.SUBMITTING, BookingOutcome.UNCERTAIN)
        await record_trip_event(
            session,
            trip_id=trip_id,
            kind=TripEventKind.BOOKING_STATUS_CHANGED,
            actor_id=actor_id,
            payload={
                "booking_id": str(booking.id),
                "item_id": str(booking.itinerary_item_id) if booking.itinerary_item_id else None,
                "from": BookingStatus.SUBMITTING,
                "to": booking.status,
            },
            clock=clock,
        )
    booking.next_check_at = now
    booking.updated_at = now
    await enqueue_job(
        session,
        JobKind.CHECK_BOOKING,
        {"booking_id": str(booking.id), "step": 0},
        clock=clock,
        run_at=now,
        correlation_id=booking.correlation_id,
    )
    await session.commit()
    return booking


async def _has_live_job(session: AsyncSession, booking_id: uuid.UUID) -> bool:
    """Whether a submit or check job for the booking is queued or running; a job the queue
    gave up on is `failed` and no longer counts."""
    live = await session.scalar(
        select(Job.id)
        .where(
            Job.kind.in_((JobKind.SUBMIT_BOOKING, JobKind.CHECK_BOOKING)),
            Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
            Job.payload["booking_id"].astext == str(booking_id),
        )
        .limit(1)
    )
    return live is not None


async def _existing_intent(
    session: AsyncSession, trip_id: uuid.UUID, data: BookingCreate
) -> Booking | None:
    """The booking already created for this intent in this trip, if its terms match the
    request; scoped to the trip, so an intent id never reveals another trip's booking."""
    booking = await session.scalar(
        select(Booking)
        .where(Booking.trip_id == trip_id, Booking.intent_id == data.intent_id)
        .execution_options(populate_existing=True)
    )
    if booking is None:
        return None
    same_request = (
        booking.itinerary_item_id == data.item_id
        and booking.offer_id == data.offer_id
        and booking.accepted_revision == data.revision
        and booking.accepted_price == data.price
    )
    if not same_request:
        raise AppError(
            ErrorCode.BOOKING_INTENT_CONFLICT,
            "This booking attempt was already made with different terms. Start a new one.",
            status.HTTP_409_CONFLICT,
        )
    return booking


def _item_has_active_booking() -> AppError:
    return AppError(
        ErrorCode.ITEM_HAS_ACTIVE_BOOKING,
        "This item already has a booking in progress or confirmed.",
        status.HTTP_409_CONFLICT,
    )
