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
    for the party and the whole option."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    offer: OfferOut
    price_basis: PriceBasis
    quoted_at: datetime
    # Every booking attempt of the item, newest first; the first one is the current booking.
    bookings: list[BookingOut]


class IssueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: IssueCode
    message: str
    item_ids: list[uuid.UUID]
    dates: list[date]


class ItineraryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    trip_version: int
    items: list[ItemOut]
    issues: list[IssueOut]
    # The sum of the items' quoted prices; an estimate, not a confirmed cost.
    estimated_total: MoneyAmount
    currency: Currency = Currency.USD
