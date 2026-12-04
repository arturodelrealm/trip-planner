"""Pure itinerary checks: totals, expiry, overlaps, trip dates, party size, and nights
without accommodation."""

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.bookings.constants import BookingStatus
from app.planning.itinerary import (
    IssueCode,
    PlannedItem,
    PriceBasis,
    TripFacts,
    estimated_total,
    itinerary_issues,
    price_basis,
)
from app.provider.interface import Category

NOW = datetime(2030, 6, 1, 12, 0, tzinfo=UTC)
SANTIAGO = timezone(timedelta(hours=-4))
TRIP = TripFacts(starts_on=date(2030, 6, 10), ends_on=date(2030, 6, 13), travelers=3)


def _at(day: int, hour: int, minute: int = 0, tz: timezone = SANTIAGO) -> datetime:
    return datetime(2030, 6, day, hour, minute, tzinfo=tz)


def _item(
    category: Category, starts_at: datetime, ends_at: datetime, **changes: object
) -> PlannedItem:
    item = PlannedItem(
        id=uuid.uuid4(),
        title=f"{category} option",
        category=category,
        starts_at=starts_at,
        ends_at=ends_at,
        travelers=3,
        available=True,
        price=Decimal("100.00"),
        valid_until=NOW + timedelta(minutes=15),
    )
    return replace(item, **changes)  # type: ignore[arg-type]


def _stay(first_night: int, checkout_day: int) -> PlannedItem:
    return _item(Category.ACCOMMODATION, _at(first_night, 15), _at(checkout_day, 11))


FULL_STAY = _stay(10, 13)


def _codes(items: list[PlannedItem]) -> list[IssueCode]:
    return [issue.code for issue in itinerary_issues(TRIP, items, NOW)]


def test_estimated_total_is_the_exact_sum_of_quoted_totals_never_multiplied() -> None:
    # A three-night stay for three travelers: the quoted price is already the total.
    items = [
        replace(FULL_STAY, price=Decimal("420.10")),
        _item(Category.ACTIVITY, _at(11, 9), _at(11, 12), price=Decimal("0.20")),
    ]

    total = estimated_total(items)

    assert total == Decimal("420.30")
    assert str(total) == "420.30"


def test_estimated_total_of_an_empty_itinerary_is_zero_with_cents() -> None:
    assert str(estimated_total([])) == "0.00"


def test_a_quote_expires_at_valid_until_measured_with_the_given_now() -> None:
    item = replace(FULL_STAY, valid_until=NOW)

    assert price_basis(item, NOW - timedelta(seconds=1)) == PriceBasis.ESTIMATE
    assert price_basis(item, NOW) == PriceBasis.EXPIRED_ESTIMATE
    assert _codes([item]) == [IssueCode.EXPIRED_QUOTE]


@pytest.mark.parametrize(
    ("current_booking", "fresh_quote", "expired_quote"),
    [
        (None, PriceBasis.ESTIMATE, PriceBasis.EXPIRED_ESTIMATE),
        (BookingStatus.SUBMITTING, PriceBasis.PENDING, PriceBasis.PENDING),
        (BookingStatus.PENDING, PriceBasis.PENDING, PriceBasis.PENDING),
        (BookingStatus.UNKNOWN, PriceBasis.UNKNOWN, PriceBasis.UNKNOWN),
        (BookingStatus.CONFIRMED, PriceBasis.CONFIRMED, PriceBasis.CONFIRMED),
        # Nothing exists at the provider, so the item is priced by its quote again.
        (BookingStatus.FAILED, PriceBasis.ESTIMATE, PriceBasis.EXPIRED_ESTIMATE),
        (BookingStatus.REJECTED, PriceBasis.ESTIMATE, PriceBasis.EXPIRED_ESTIMATE),
    ],
)
def test_the_current_booking_sets_the_price_basis_whatever_the_quote_expiry(
    current_booking: BookingStatus | None, fresh_quote: PriceBasis, expired_quote: PriceBasis
) -> None:
    item = replace(FULL_STAY, valid_until=NOW)

    assert price_basis(item, NOW - timedelta(seconds=1), current_booking) == fresh_quote
    assert price_basis(item, NOW, current_booking) == expired_quote


def test_a_complete_valid_itinerary_has_no_issues() -> None:
    items = [
        FULL_STAY,
        _item(Category.TRANSPORT, _at(10, 8), _at(10, 10)),
        _item(Category.ACTIVITY, _at(11, 9), _at(11, 12)),
    ]

    assert _codes(items) == []


def test_two_activities_overlapping_by_one_minute_conflict() -> None:
    first = _item(Category.ACTIVITY, _at(11, 9), _at(11, 12))
    second = _item(Category.ACTIVITY, _at(11, 11, 59), _at(11, 14))

    issues = itinerary_issues(TRIP, [FULL_STAY, first, second], NOW)

    assert [(issue.code, issue.item_ids) for issue in issues] == [
        (IssueCode.SCHEDULE_OVERLAP, (first.id, second.id))
    ]


def test_back_to_back_items_do_not_conflict() -> None:
    transport = _item(Category.TRANSPORT, _at(11, 7), _at(11, 9))
    activity = _item(Category.ACTIVITY, _at(11, 9), _at(11, 12))

    assert _codes([FULL_STAY, transport, activity]) == []


def test_overlap_is_compared_as_instants_across_offsets() -> None:
    # 10:00 at -04:00 is 11:00 at -03:00, so these overlap by an hour despite the wall times.
    minus_three = timezone(timedelta(hours=-3))
    transport = _item(Category.TRANSPORT, _at(11, 9), _at(11, 11))
    activity = _item(Category.ACTIVITY, _at(11, 11, tz=minus_three), _at(11, 13, tz=minus_three))
    later = _item(Category.ACTIVITY, _at(11, 12, tz=minus_three), _at(11, 13, tz=minus_three))

    assert _codes([FULL_STAY, transport, activity]) == [IssueCode.SCHEDULE_OVERLAP]
    assert _codes([FULL_STAY, transport, later]) == []


def test_a_stay_never_conflicts_with_transport_or_activities() -> None:
    activity = _item(Category.ACTIVITY, _at(11, 9), _at(11, 12))
    transport = _item(Category.TRANSPORT, _at(12, 20), _at(12, 23))

    assert _codes([FULL_STAY, activity, transport]) == []


def test_two_stays_on_the_same_night_conflict() -> None:
    assert _codes([FULL_STAY, _stay(12, 13)]) == [IssueCode.SCHEDULE_OVERLAP]


def test_outside_trip_dates_uses_the_local_date_not_utc() -> None:
    # 23:30 on the last day at -04:00 is already the next day in UTC; it is still inside.
    late = _item(Category.ACTIVITY, _at(13, 20), _at(13, 23, 30))
    after = _item(Category.ACTIVITY, _at(14, 9), _at(14, 10))
    before = _item(Category.TRANSPORT, _at(9, 22), _at(10, 2))

    issues = itinerary_issues(TRIP, [FULL_STAY, late, after, before], NOW)

    assert [(issue.code, issue.item_ids) for issue in issues] == [
        (IssueCode.OUTSIDE_TRIP_DATES, (after.id,)),
        (IssueCode.OUTSIDE_TRIP_DATES, (before.id,)),
    ]


def test_party_size_mismatch_and_unavailable_offers_are_reported() -> None:
    small = replace(FULL_STAY, travelers=2, available=False)

    assert _codes([small]) == [IssueCode.OFFER_UNAVAILABLE, IssueCode.TRAVELERS_MISMATCH]


def test_nights_without_accommodation_lists_each_uncovered_night() -> None:
    issues = itinerary_issues(TRIP, [_stay(11, 12)], NOW)

    assert [(issue.code, issue.dates) for issue in issues] == [
        (IssueCode.NIGHTS_WITHOUT_ACCOMMODATION, (date(2030, 6, 10), date(2030, 6, 12)))
    ]


def test_an_empty_itinerary_reports_every_night_without_accommodation() -> None:
    issues = itinerary_issues(TRIP, [], NOW)

    assert issues[0].dates == (date(2030, 6, 10), date(2030, 6, 11), date(2030, 6, 12))


def test_a_one_day_trip_needs_no_accommodation() -> None:
    day_trip = TripFacts(starts_on=date(2030, 6, 10), ends_on=date(2030, 6, 10), travelers=3)

    assert itinerary_issues(day_trip, [], NOW) == []
