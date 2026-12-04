"""Pure pricing lines and budget totals: plain data in, plain data out, no I/O.

Offer prices are totals for the whole party and option, so nothing is multiplied by nights
or travelers. Provider amounts have two decimals, so every sum here is exact; the only
rounded value is the per-traveler figure, which is for display and never summed.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from app.bookings.constants import BookingStatus
from app.core.money import CENT
from app.planning.itinerary import Issue, IssueCode, PlannedItem, PriceBasis, price_basis

_ZERO = Decimal("0.00")
_ACCEPTED_BASES = (PriceBasis.CONFIRMED, PriceBasis.PENDING, PriceBasis.UNKNOWN)


@dataclass(frozen=True)
class PricingLine:
    item_id: uuid.UUID
    basis: PriceBasis
    amount: Decimal


@dataclass(frozen=True)
class BudgetTotals:
    budget_amount: Decimal
    confirmed: Decimal
    pending: Decimal
    unknown: Decimal
    estimate: Decimal
    expired_estimate: Decimal
    outstanding_estimates: Decimal
    projected_total: Decimal
    budget_remaining: Decimal
    projected_per_traveler: Decimal


def pricing_line(
    item: PlannedItem,
    now: datetime,
    booking_status: BookingStatus | None,
    accepted_price: Decimal | None,
) -> PricingLine:
    """A booked or in-flight item counts at the price accepted for its booking, since that is
    what the provider was asked to charge; every other item counts at its last quote."""
    basis = price_basis(item, now, booking_status)
    if basis not in _ACCEPTED_BASES:
        return PricingLine(item.id, basis, item.price)
    if accepted_price is None:
        raise ValueError(f"a {basis} line needs the booking's accepted price")
    return PricingLine(item.id, basis, accepted_price)


def budget_totals(lines: list[PricingLine], budget_amount: Decimal, travelers: int) -> BudgetTotals:
    by_basis = {basis: _ZERO for basis in PriceBasis}
    for line in lines:
        by_basis[line.basis] += line.amount
    projected = sum(by_basis.values(), _ZERO)
    return BudgetTotals(
        budget_amount=budget_amount,
        confirmed=by_basis[PriceBasis.CONFIRMED],
        pending=by_basis[PriceBasis.PENDING],
        unknown=by_basis[PriceBasis.UNKNOWN],
        estimate=by_basis[PriceBasis.ESTIMATE],
        expired_estimate=by_basis[PriceBasis.EXPIRED_ESTIMATE],
        outstanding_estimates=by_basis[PriceBasis.ESTIMATE] + by_basis[PriceBasis.EXPIRED_ESTIMATE],
        projected_total=projected,
        budget_remaining=budget_amount - projected,
        projected_per_traveler=(projected / travelers).quantize(CENT, rounding=ROUND_HALF_UP),
    )


def budget_exceeded(totals: BudgetTotals) -> Issue | None:
    if totals.projected_total <= totals.budget_amount:
        return None
    return Issue(
        IssueCode.BUDGET_EXCEEDED,
        f"The projected total of USD {totals.projected_total:.2f}, which includes estimates, "
        f"exceeds the budget of USD {totals.budget_amount:.2f} "
        f"by USD {-totals.budget_remaining:.2f}.",
    )
