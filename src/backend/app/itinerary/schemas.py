import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from app.bookings.schemas import BookingOut
from app.core.money import Currency, MoneyAmount
from app.planning.itinerary import IssueCode, PriceBasis
from app.search.schemas import OfferId, OfferOut


class ItemCreate(BaseModel):
    """Only the offer id is accepted: price and schedule come from the provider, never from
    the client."""

    model_config = ConfigDict(extra="forbid")

    offer_id: OfferId
    expected_version: int = Field(ge=1)


class ItemOut(BaseModel):
    """`offer` is the last quote: an estimate, never a booking. `offer.price` is the total
    for the party and the whole option. `price` is what the item counts toward the totals:
    the accepted price of its current booking when `price_basis` is confirmed, pending or
    unknown, otherwise the last quote."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    offer: OfferOut
    price_basis: PriceBasis
    price: MoneyAmount
    quoted_at: datetime
    # Every booking attempt of the item, newest first; the first one is the current booking.
    bookings: list[BookingOut]


class IssueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: IssueCode
    message: str
    item_ids: list[uuid.UUID]
    dates: list[date]


class BudgetOut(BaseModel):
    """Subtotals per price basis and the totals are exact sums of line prices.
    `outstanding_estimates` is estimate plus expired estimate; `projected_total` counts every
    line; `budget_remaining` is negative when over budget. `projected_per_traveler` is rounded
    half-up to cents for display only."""

    model_config = ConfigDict(from_attributes=True)

    budget_amount: MoneyAmount
    confirmed: MoneyAmount
    pending: MoneyAmount
    unknown: MoneyAmount
    estimate: MoneyAmount
    expired_estimate: MoneyAmount
    outstanding_estimates: MoneyAmount
    projected_total: MoneyAmount
    budget_remaining: MoneyAmount
    projected_per_traveler: MoneyAmount
    currency: Currency = Currency.USD


class ItineraryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    trip_version: int
    items: list[ItemOut]
    issues: list[IssueOut]
    budget: BudgetOut
