import uuid

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import AppError, ErrorCode, field_error
from app.itinerary.models import ItineraryItem
from app.itinerary.schemas import ItemCreate, ItemsReorder
from app.itinerary.snapshot import dump_offer, load_offer
from app.provider.interface import (
    Offer,
    ProviderError,
    ProviderNotFound,
    ProviderRateLimited,
    TravelProvider,
)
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
    """Selects an offer for the trip at its current terms, appended at the end. The terms
    come from the provider, so a client can never set a price or schedule."""
    # Give the connection back to the pool before waiting on the provider; nothing is
    # locked or written until the provider has answered.
    await session.rollback()
    offer = await _current_offer(provider, data.offer_id)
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
    # The version bump locks the trip row, so these reads see every committed item.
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
    last_position = await session.scalar(
        select(func.max(ItineraryItem.position)).where(ItineraryItem.trip_id == trip_id)
    )
    session.add(
        ItineraryItem(
            id=item_id,
            trip_id=trip_id,
            position=0 if last_position is None else last_position + 1,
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


async def reorder_items(
    session: AsyncSession,
    *,
    trip_id: uuid.UUID,
    actor_id: uuid.UUID,
    data: ItemsReorder,
    clock: Clock,
) -> None:
    """Rewrites positions to follow `data.item_ids`, which must list every current item
    exactly once."""
    await record_trip_change(
        session,
        trip_id=trip_id,
        expected_version=data.expected_version,
        kind=TripEventKind.ITEMS_REORDERED,
        actor_id=actor_id,
        payload={"item_ids": [str(item_id) for item_id in data.item_ids]},
        clock=clock,
    )
    items = {
        item.id: item
        for item in await session.scalars(
            select(ItineraryItem).where(ItineraryItem.trip_id == trip_id)
        )
    }
    if len(data.item_ids) != len(items) or set(data.item_ids) != items.keys():
        raise field_error(
            "body.item_ids", "List every item of the itinerary exactly once, in the new order."
        )
    for position, item_id in enumerate(data.item_ids):
        items[item_id].position = position
    await session.commit()


async def _current_offer(provider: TravelProvider, offer_id: str) -> Offer:
    try:
        return await provider.get_offer(offer_id)
    except ProviderNotFound as exc:
        raise AppError(
            ErrorCode.OFFER_NOT_FOUND,
            "The provider no longer offers this option.",
            status.HTTP_404_NOT_FOUND,
            details={"provider_request_id": exc.request_id},
        ) from exc
    except ProviderError as exc:
        retry_after = exc.retry_after if isinstance(exc, ProviderRateLimited) else None
        raise AppError(
            ErrorCode.PROVIDER_UNAVAILABLE,
            "The provider could not confirm this option's current terms, so it was not "
            "added. Try again shortly.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
            details={"provider_request_id": exc.request_id},
            headers={"Retry-After": str(retry_after)} if retry_after is not None else None,
        ) from exc


def _event_payload(item_id: uuid.UUID, offer: Offer) -> dict[str, str]:
    """Enough to explain the change later without reading the item, which may be gone."""
    return {
        "item_id": str(item_id),
        "offer_id": offer.id,
        "title": offer.title,
        "category": offer.category,
        "price": str(offer.price),
    }
