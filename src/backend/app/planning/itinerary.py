"""Pure itinerary checks and estimate totals: plain data in, plain data out, no I/O.

The scheduling rules are deliberately simple and are explained in the UI and README:
- Schedules are half-open intervals compared as instants, so back-to-back items never
  conflict. There are no travel-time buffers or transfer rules.
- Transport and activities conflict with each other; stays conflict with other stays. A
  stay never conflicts with transport or an activity, since the room is kept while out.
- Dates (trip window, nights covered) use each item's local date at its own offset.
"""

import itertools
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from app.bookings.constants import BookingStatus
from app.provider.interface import Category


class PriceBasis(StrEnum):
    ESTIMATE = "estimate"
    EXPIRED_ESTIMATE = "expired_estimate"
    # The price of the current booking: accepted, then confirmed by the provider or not yet.
    CONFIRMED = "confirmed"
    PENDING = "pending"
    UNKNOWN = "unknown"


_BOOKED_BASIS = {
    BookingStatus.CONFIRMED: PriceBasis.CONFIRMED,
    BookingStatus.PENDING: PriceBasis.PENDING,
    BookingStatus.SUBMITTING: PriceBasis.PENDING,
    BookingStatus.UNKNOWN: PriceBasis.UNKNOWN,
}


class IssueCode(StrEnum):
    EXPIRED_QUOTE = "EXPIRED_QUOTE"
    OFFER_UNAVAILABLE = "OFFER_UNAVAILABLE"
    SCHEDULE_OVERLAP = "SCHEDULE_OVERLAP"
    OUTSIDE_TRIP_DATES = "OUTSIDE_TRIP_DATES"
    TRAVELERS_MISMATCH = "TRAVELERS_MISMATCH"
    NIGHTS_WITHOUT_ACCOMMODATION = "NIGHTS_WITHOUT_ACCOMMODATION"


@dataclass(frozen=True)
class TripFacts:
    starts_on: date
    ends_on: date
    travelers: int


@dataclass(frozen=True)
class PlannedItem:
    """An itinerary item's last quote. `starts_at` and `ends_at` keep the provider's offset."""

    id: uuid.UUID
    title: str
    category: Category
    starts_at: datetime
    ends_at: datetime
    travelers: int
    available: bool
    price: Decimal
    valid_until: datetime


@dataclass(frozen=True)
class Issue:
    code: IssueCode
    message: str
    item_ids: tuple[uuid.UUID, ...] = ()
    dates: tuple[date, ...] = ()


def price_basis(
    item: PlannedItem, now: datetime, current_booking: BookingStatus | None = None
) -> PriceBasis:
    """A failed or rejected booking left nothing at the provider, so the item falls back to
    its quote."""
    if current_booking is not None and current_booking in _BOOKED_BASIS:
        return _BOOKED_BASIS[current_booking]
    return PriceBasis.EXPIRED_ESTIMATE if item.valid_until <= now else PriceBasis.ESTIMATE


def estimated_total(items: list[PlannedItem]) -> Decimal:
    """Exact sum of the quoted totals. Each price already covers the whole party and the whole
    option, so nothing is multiplied by nights or travelers."""
    return sum((item.price for item in items), Decimal("0.00"))


def itinerary_issues(trip: TripFacts, items: list[PlannedItem], now: datetime) -> list[Issue]:
    issues: list[Issue] = []
    for item in items:
        if price_basis(item, now) == PriceBasis.EXPIRED_ESTIMATE:
            issues.append(
                Issue(
                    IssueCode.EXPIRED_QUOTE,
                    f'The price of "{item.title}" expired; it may have changed.',
                    (item.id,),
                )
            )
        if not item.available:
            issues.append(
                Issue(
                    IssueCode.OFFER_UNAVAILABLE,
                    f'"{item.title}" was unavailable at its last quote.',
                    (item.id,),
                )
            )
        if item.starts_at.date() < trip.starts_on or item.ends_at.date() > trip.ends_on:
            issues.append(
                Issue(
                    IssueCode.OUTSIDE_TRIP_DATES,
                    f'"{item.title}" is scheduled outside the trip dates.',
                    (item.id,),
                )
            )
        if item.travelers != trip.travelers:
            issues.append(
                Issue(
                    IssueCode.TRAVELERS_MISMATCH,
                    f'"{item.title}" is quoted for {item.travelers} travelers; '
                    f"the trip has {trip.travelers}.",
                    (item.id,),
                )
            )
    issues.extend(_overlaps(items))
    uncovered = _nights_without_accommodation(trip, items)
    if uncovered:
        issues.append(
            Issue(
                IssueCode.NIGHTS_WITHOUT_ACCOMMODATION,
                f"{len(uncovered)} of the trip's nights have no accommodation.",
                dates=uncovered,
            )
        )
    return issues


def _conflict(a: PlannedItem, b: PlannedItem) -> bool:
    stays = (a.category == Category.ACCOMMODATION, b.category == Category.ACCOMMODATION)
    if stays[0] != stays[1]:
        return False
    return a.starts_at < b.ends_at and b.starts_at < a.ends_at


def _overlaps(items: list[PlannedItem]) -> list[Issue]:
    return [
        Issue(
            IssueCode.SCHEDULE_OVERLAP,
            f'"{a.title}" and "{b.title}" overlap in time.',
            (a.id, b.id),
        )
        for a, b in itertools.combinations(items, 2)
        if _conflict(a, b)
    ]


def _nights_without_accommodation(trip: TripFacts, items: list[PlannedItem]) -> tuple[date, ...]:
    """A night is named by its date; a stay covers each night from its local check-in date
    up to, not including, its local check-out date."""
    covered: set[date] = set()
    for item in items:
        if item.category == Category.ACCOMMODATION:
            covered.update(_days(item.starts_at.date(), item.ends_at.date()))
    return tuple(night for night in _days(trip.starts_on, trip.ends_on) if night not in covered)


def _days(first: date, end: date) -> list[date]:
    return [first + timedelta(days=offset) for offset in range((end - first).days)]
