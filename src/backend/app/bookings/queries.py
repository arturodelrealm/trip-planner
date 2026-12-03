"""Read-only booking queries, reused by routers and MCP tools; never import the service."""

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from fastapi import status
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bookings.constants import ACTIVE_STATUSES, ReviewField
from app.bookings.models import Booking
from app.core.clock import Clock
from app.core.errors import AppError, ErrorCode
from app.core.money import CENT
from app.itinerary.models import ItineraryItem
from app.provider.interface import Offer, TravelProvider
from app.provider.offers import current_offer
from app.provider.snapshot import load_offer


@dataclass(frozen=True)
class Schedule:
    starts_at: datetime
    ends_at: datetime


@dataclass(frozen=True)
class TermChange:
    field: ReviewField
    previous: str | bool | Schedule
    current: str | bool | Schedule


@dataclass(frozen=True)
class BookingReview:
    item_id: uuid.UUID
    offer: Offer
    quoted: Offer
    changes: list[TermChange]
    requires_acceptance: bool
    can_book: bool
    reviewed_at: datetime


async def get_trip_item(
    session: AsyncSession, trip_id: uuid.UUID, item_id: uuid.UUID
) -> ItineraryItem:
    """The item, only if it belongs to the trip the caller was authorized for."""
    item = await session.scalar(
        select(ItineraryItem).where(ItineraryItem.id == item_id, ItineraryItem.trip_id == trip_id)
    )
    if item is None:
        raise item_not_found()
    return item


def item_not_found() -> AppError:
    return AppError(
        ErrorCode.ITEM_NOT_FOUND,
        "This item is not in the trip's itinerary.",
        status.HTTP_404_NOT_FOUND,
    )


async def list_trip_bookings(session: AsyncSession, trip_id: uuid.UUID) -> list[Booking]:
    """Every booking of the trip, newest first, including those whose item was removed."""
    return list(
        await session.scalars(
            select(Booking)
            .where(Booking.trip_id == trip_id)
            .order_by(Booking.created_at.desc(), Booking.id.desc())
            .execution_options(populate_existing=True)
        )
    )


async def get_trip_booking(
    session: AsyncSession, trip_id: uuid.UUID, booking_id: uuid.UUID
) -> Booking:
    """The booking, only if it belongs to the trip the caller was authorized for."""
    booking = await session.scalar(
        select(Booking)
        .where(Booking.id == booking_id, Booking.trip_id == trip_id)
        .execution_options(populate_existing=True)
    )
    if booking is None:
        raise AppError(
            ErrorCode.BOOKING_NOT_FOUND,
            "This booking is not in the trip.",
            status.HTTP_404_NOT_FOUND,
        )
    return booking


async def bookings_by_item(
    session: AsyncSession, trip_id: uuid.UUID
) -> dict[uuid.UUID, list[Booking]]:
    """The trip's bookings grouped by itinerary item, each list newest first, so its first
    booking is the item's current one."""
    grouped: dict[uuid.UUID, list[Booking]] = defaultdict(list)
    for booking in await list_trip_bookings(session, trip_id):
        if booking.itinerary_item_id is not None:
            grouped[booking.itinerary_item_id].append(booking)
    return grouped


async def has_active_booking(session: AsyncSession, item_id: uuid.UUID) -> bool:
    return bool(
        await session.scalar(
            select(
                exists().where(
                    Booking.itinerary_item_id == item_id, Booking.status.in_(ACTIVE_STATUSES)
                )
            )
        )
    )


async def review_booking(
    session: AsyncSession,
    *,
    trip_id: uuid.UUID,
    item_id: uuid.UUID,
    provider: TravelProvider,
    clock: Clock,
) -> BookingReview:
    """The offer's live terms compared with the item's quote. Writes nothing."""
    item = await get_trip_item(session, trip_id, item_id)
    quoted = load_offer(item.quote_snapshot)
    active = await has_active_booking(session, item.id)
    # Give the connection back to the pool before waiting on the provider; the rollback
    # expires the item, so only values read before it are used afterwards.
    await session.rollback()
    offer = await current_offer(
        provider,
        quoted.id,
        unavailable_message="The provider could not confirm this option's current terms. "
        "Try again shortly.",
    )
    changes = _term_changes(quoted, offer)
    return BookingReview(
        item_id=item_id,
        offer=offer,
        quoted=quoted,
        changes=changes,
        requires_acceptance=bool(changes),
        can_book=offer.available and not active,
        reviewed_at=clock.now(),
    )


def _term_changes(quoted: Offer, current: Offer) -> list[TermChange]:
    changes: list[TermChange] = []
    if quoted.price != current.price:
        changes.append(
            TermChange(
                ReviewField.PRICE,
                str(quoted.price.quantize(CENT)),
                str(current.price.quantize(CENT)),
            )
        )
    if quoted.revision != current.revision:
        changes.append(TermChange(ReviewField.REVISION, quoted.revision, current.revision))
    if quoted.available != current.available:
        changes.append(TermChange(ReviewField.AVAILABILITY, quoted.available, current.available))
    # Aware datetimes compare as instants, so an offset change alone is not a change.
    if quoted.starts_at != current.starts_at or quoted.ends_at != current.ends_at:
        changes.append(
            TermChange(
                ReviewField.SCHEDULE,
                Schedule(quoted.starts_at, quoted.ends_at),
                Schedule(current.starts_at, current.ends_at),
            )
        )
    return changes
