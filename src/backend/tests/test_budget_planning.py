"""Pure pricing lines and budget totals: basis per booking status, exact sums, rounding, and
the budget comparison."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.bookings.constants import BookingStatus
from app.planning.budget import PricingLine, budget_exceeded, budget_totals, pricing_line
from app.planning.itinerary import IssueCode, PlannedItem, PriceBasis
from app.provider.interface import Category

NOW = datetime(2030, 6, 1, 12, 0, tzinfo=UTC)
QUOTE = Decimal("120.00")
ACCEPTED = Decimal("150.00")

BOOKED = {
    BookingStatus.SUBMITTING: PriceBasis.PENDING,
    BookingStatus.PENDING: PriceBasis.PENDING,
    BookingStatus.UNKNOWN: PriceBasis.UNKNOWN,
    BookingStatus.CONFIRMED: PriceBasis.CONFIRMED,
}


def _item(
    price: Decimal = QUOTE, valid_until: datetime = NOW + timedelta(minutes=15)
) -> PlannedItem:
    return PlannedItem(
        id=uuid.uuid4(),
        title="Hotel",
        category=Category.ACCOMMODATION,
        starts_at=datetime(2030, 6, 10, 15, tzinfo=UTC),
        ends_at=datetime(2030, 6, 14, 11, tzinfo=UTC),
        travelers=3,
        available=True,
        price=price,
        valid_until=valid_until,
    )


def _line(basis: PriceBasis, amount: str) -> PricingLine:
    return PricingLine(uuid.uuid4(), basis, Decimal(amount))


@pytest.mark.parametrize("expired", [False, True])
@pytest.mark.parametrize("status", [None, *BookingStatus])
def test_each_booking_status_picks_the_basis_amount_and_subtotal(
    status: BookingStatus | None, expired: bool
) -> None:
    item = _item(valid_until=NOW if expired else NOW + timedelta(minutes=15))

    line = pricing_line(item, NOW, status, ACCEPTED)
    totals = budget_totals([line], Decimal("1000.00"), travelers=3)

    if status in BOOKED:
        assert (line.basis, line.amount) == (BOOKED[status], ACCEPTED)
    else:
        quote_basis = PriceBasis.EXPIRED_ESTIMATE if expired else PriceBasis.ESTIMATE
        assert (line.basis, line.amount) == (quote_basis, QUOTE)
    subtotals = {
        PriceBasis.CONFIRMED: totals.confirmed,
        PriceBasis.PENDING: totals.pending,
        PriceBasis.UNKNOWN: totals.unknown,
        PriceBasis.ESTIMATE: totals.estimate,
        PriceBasis.EXPIRED_ESTIMATE: totals.expired_estimate,
    }
    assert {basis: value for basis, value in subtotals.items() if value} == {
        line.basis: line.amount
    }
    assert totals.projected_total == line.amount


@pytest.mark.parametrize("status", list(BOOKED))
def test_a_booked_line_without_its_accepted_price_is_an_error(status: BookingStatus) -> None:
    with pytest.raises(ValueError):
        pricing_line(_item(), NOW, status, None)


def test_totals_are_exact_sums_across_bases() -> None:
    lines = [
        _line(PriceBasis.ESTIMATE, "0.10"),
        _line(PriceBasis.EXPIRED_ESTIMATE, "0.20"),
        _line(PriceBasis.CONFIRMED, "1234567.89"),
        _line(PriceBasis.PENDING, "10.01"),
        _line(PriceBasis.UNKNOWN, "5.05"),
    ]

    totals = budget_totals(lines, Decimal("2000000.00"), travelers=2)

    assert str(totals.projected_total) == "1234583.25"
    assert totals.outstanding_estimates == Decimal("0.30")
    assert (
        totals.confirmed + totals.pending + totals.unknown + totals.outstanding_estimates
        == totals.projected_total
    )
    assert str(totals.budget_remaining) == "765416.75"


def test_a_multi_night_stay_for_several_travelers_counts_its_price_once() -> None:
    line = pricing_line(_item(price=Decimal("900.00")), NOW, None, None)

    totals = budget_totals([line], Decimal("5000.00"), travelers=3)

    assert totals.estimate == totals.projected_total == Decimal("900.00")


@pytest.mark.parametrize(
    ("projected", "travelers", "per_traveler"),
    [("100.00", 3, "33.33"), ("200.00", 3, "66.67"), ("0.05", 2, "0.03")],
)
def test_per_traveler_rounds_half_up_to_cents_without_changing_the_total(
    projected: str, travelers: int, per_traveler: str
) -> None:
    totals = budget_totals([_line(PriceBasis.ESTIMATE, projected)], Decimal("1000.00"), travelers)

    assert str(totals.projected_per_traveler) == per_traveler
    assert str(totals.projected_total) == projected


def test_an_empty_itinerary_with_a_zero_budget_is_within_budget() -> None:
    totals = budget_totals([], Decimal("0.00"), travelers=1)

    assert str(totals.projected_total) == str(totals.budget_remaining) == "0.00"
    assert str(totals.projected_per_traveler) == "0.00"
    assert budget_exceeded(totals) is None


def test_a_total_equal_to_the_budget_is_not_exceeded() -> None:
    totals = budget_totals([_line(PriceBasis.ESTIMATE, "500.00")], Decimal("500.00"), 2)

    assert str(totals.budget_remaining) == "0.00"
    assert budget_exceeded(totals) is None


@pytest.mark.parametrize(("budget", "amount"), [("499.99", "500.00"), ("0.00", "0.01")])
def test_one_cent_over_the_budget_is_exceeded(budget: str, amount: str) -> None:
    totals = budget_totals([_line(PriceBasis.CONFIRMED, amount)], Decimal(budget), 2)

    issue = budget_exceeded(totals)

    assert str(totals.budget_remaining) == "-0.01"
    assert issue is not None
    assert issue.code == IssueCode.BUDGET_EXCEEDED
    assert (issue.item_ids, issue.dates) == ((), ())
    assert f"USD {amount}" in issue.message
    assert f"USD {budget}" in issue.message
    assert "by USD 0.01" in issue.message
