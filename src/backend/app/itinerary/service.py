import uuid

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import AppError, ErrorCode
from app.itinerary.models import ItineraryItem
from app.itinerary.schemas import ItemCreate
from app.provider.interface import Offer, TravelProvider
from app.provider.offers import current_offer
from app.provider.snapshot import dump_offer, load_offer
from app.trips.constants import TripEventKind
from app.trips.service import record_trip_change


async def add_item(
    session: AsyncSession,
    *,
    trip_id: uuid.UUID,
    actor_id: uuid.UUID,
    data: ItemCreate,
    provider: TravelProvider,
    clock: Clock,
) -> uuid.UUID:
    """Selects an offer for the trip at its current terms. The terms come from the provider,
    so a client can never set a price or schedule."""
    # Give the connection back to the pool before waiting on the provider; nothing is
    # locked or written until the provider has answered.
    await session.rollback()
    offer = await current_offer(
        provider,
        data.offer_id,
        unavailable_message="The provider could not confirm this option's current terms, so "
        "it was not added. Try again shortly.",
    )
    if not offer.available:
        raise AppError(
            ErrorCode.OFFER_UNAVAILABLE,
            "This option is no longer available, so it was not added.",
            status.HTTP_409_CONFLICT,
        )
    item_id = uuid.uuid4()
    await record_trip_change(
        session,
        trip_id=trip_id,
        expected_version=data.expected_version,
        kind=TripEventKind.ITEM_ADDED,
        actor_id=actor_id,
        payload=_event_payload(item_id, offer),
        clock=clock,
    )
    # The version bump locks the trip row, so this read sees every committed item.
    already_added = await session.scalar(
        select(ItineraryItem.id).where(
            ItineraryItem.trip_id == trip_id, ItineraryItem.offer_id == offer.id
        )
    )
    if already_added is not None:
        raise AppError(
            ErrorCode.ITEM_ALREADY_IN_ITINERARY,
            "This option is already in the itinerary.",
            status.HTTP_409_CONFLICT,
        )
    session.add(
        ItineraryItem(
            id=item_id,
            trip_id=trip_id,
            offer_id=offer.id,
            category=offer.category,
            quote_snapshot=dump_offer(offer),
            quoted_price=offer.price,
            quote_revision=offer.revision,
            valid_until=offer.valid_until,
            starts_at=offer.starts_at,
            ends_at=offer.ends_at,
            quoted_at=clock.now(),
        )
    )
    await session.commit()
    return item_id


async def remove_item(
    session: AsyncSession,
    *,
    trip_id: uuid.UUID,
    actor_id: uuid.UUID,
    item_id: uuid.UUID,
    expected_version: int,
    clock: Clock,
) -> None:
    """Deletes the item; the `item_removed` event keeps what it was."""
    item = await session.scalar(
        select(ItineraryItem).where(ItineraryItem.id == item_id, ItineraryItem.trip_id == trip_id)
    )
    if item is None:
        raise AppError(
            ErrorCode.ITEM_NOT_FOUND,
            "This item is not in the trip's itinerary.",
            status.HTTP_404_NOT_FOUND,
        )
    await record_trip_change(
        session,
        trip_id=trip_id,
        expected_version=expected_version,
        kind=TripEventKind.ITEM_REMOVED,
        actor_id=actor_id,
        payload=_event_payload(item.id, load_offer(item.quote_snapshot)),
        clock=clock,
    )
    await session.delete(item)
    await session.commit()


def _event_payload(item_id: uuid.UUID, offer: Offer) -> dict[str, str]:
    """Enough to explain the change later without reading the item, which may be gone."""
    return {
        "item_id": str(item_id),
        "offer_id": offer.id,
        "title": offer.title,
        "category": offer.category,
        "price": str(offer.price),
    }
