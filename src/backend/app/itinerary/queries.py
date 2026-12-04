import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bookings.models import Booking
from app.bookings.queries import bookings_by_item
from app.itinerary.models import ItineraryItem
from app.planning.budget import (
    BudgetTotals,
    PricingLine,
    budget_exceeded,
    budget_totals,
    pricing_line,
)
from app.planning.itinerary import Issue, PlannedItem, PriceBasis, TripFacts, itinerary_issues
from app.provider.interface import Offer
from app.provider.snapshot import load_offer
from app.trips.models import Trip


@dataclass(frozen=True)
class ItemView:
    id: uuid.UUID
    offer: Offer
    price_basis: PriceBasis
    # What the item counts toward the totals: its accepted or its quoted price, per its basis.
    price: Decimal
    quoted_at: datetime
    # Newest first; the first one is the current booking.
    bookings: list[Booking]


@dataclass(frozen=True)
class ItineraryView:
    trip_version: int
    items: list[ItemView]
    issues: list[Issue]
    budget: BudgetTotals


async def get_itinerary(session: AsyncSession, trip_id: uuid.UUID, now: datetime) -> ItineraryView:
    """Items in schedule order (start, then end, as instants), with their bookings, priced
    lines, the budget totals and the itinerary's issues as of `now`. Callers authorize
    first; the trip must exist."""
    trip = (
        await session.execute(
            select(Trip).where(Trip.id == trip_id).execution_options(populate_existing=True)
        )
    ).scalar_one()
    rows = (
        await session.scalars(
            select(ItineraryItem)
            .where(ItineraryItem.trip_id == trip_id)
            .order_by(ItineraryItem.starts_at, ItineraryItem.ends_at, ItineraryItem.id)
            .execution_options(populate_existing=True)
        )
    ).all()
    offers = [load_offer(row.quote_snapshot) for row in rows]
    bookings = await bookings_by_item(session, trip_id)
    planned = [_planned(row.id, offer) for row, offer in zip(rows, offers, strict=True)]
    items: list[ItemView] = []
    lines: list[PricingLine] = []
    for row, offer, item in zip(rows, offers, planned, strict=True):
        history = bookings.get(row.id, [])
        current = history[0] if history else None
        line = pricing_line(
            item,
            now,
            current.status if current else None,
            current.accepted_price if current else None,
        )
        lines.append(line)
        items.append(
            ItemView(
                id=row.id,
                offer=offer,
                price_basis=line.basis,
                price=line.amount,
                quoted_at=row.quoted_at,
                bookings=history,
            )
        )
    facts = TripFacts(starts_on=trip.starts_on, ends_on=trip.ends_on, travelers=trip.travelers)
    totals = budget_totals(lines, trip.budget_amount, trip.travelers)
    issues = itinerary_issues(facts, planned, now)
    overrun = budget_exceeded(totals)
    if overrun is not None:
        issues.append(overrun)
    return ItineraryView(trip_version=trip.version, items=items, issues=issues, budget=totals)


def _planned(item_id: uuid.UUID, offer: Offer) -> PlannedItem:
    return PlannedItem(
        id=item_id,
        title=offer.title,
        category=offer.category,
        starts_at=offer.starts_at,
        ends_at=offer.ends_at,
        travelers=offer.travelers,
        available=offer.available,
        price=offer.price,
        valid_until=offer.valid_until,
    )
