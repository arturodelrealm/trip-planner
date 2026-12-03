import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.money import Currency, MoneyAmount
from app.planning.itinerary import IssueCode, PriceBasis
from app.search.schemas import OfferOut

# The contract's offerId bounds.
OfferId = Annotated[str, StringConstraints(min_length=1, max_length=128)]


class ItemCreate(BaseModel):
    """Only the offer id is accepted: price and schedule come from the provider, never from
    the client."""

    model_config = ConfigDict(extra="forbid")

    offer_id: OfferId
    expected_version: int = Field(ge=1)


class ItemsReorder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_ids: list[uuid.UUID] = Field(max_length=500)
    expected_version: int = Field(ge=1)


class ItemOut(BaseModel):
    """`offer` is the last quote: an estimate, never a booking. `offer.price` is the total
    for the party and the whole option."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    position: int
    offer: OfferOut
    price_basis: PriceBasis
    quoted_at: datetime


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
