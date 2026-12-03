import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.money import Currency, MoneyAmount
from app.provider.interface import Category, SupplierWarningCode
from app.search.constants import SearchStatus
from app.trips.constants import MAX_TRAVELERS, MIN_TRAVELERS

# Location bounds match the provider's SearchRequest.destination and origin.
_Location = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
# The contract's offerId bounds.
OfferId = Annotated[str, StringConstraints(min_length=1, max_length=128)]


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Category
    # Omitted: every trip destination.
    destination: _Location | None = None
    # Required for transport, ignored otherwise; trips do not store an origin.
    origin: _Location | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    travelers: int | None = Field(default=None, ge=MIN_TRAVELERS, le=MAX_TRAVELERS)


class OfferOut(BaseModel):
    """An estimate, not a booking or a guaranteed price. `price` is the total for every
    traveler and the whole option."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    provider_id: str
    category: Category
    title: str
    description: str
    destination: str
    origin: str | None
    starts_at: datetime
    ends_at: datetime
    travelers: int
    price: MoneyAmount
    currency: Currency
    revision: str
    available: bool
    valid_until: datetime
    restrictions: list[str]


class SupplierWarningOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider_id: str
    code: SupplierWarningCode
    message: str


class ResultGroupOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    destination: str
    status: SearchStatus
    # When the provider ran the search; with `cached`, this tells how old the result is.
    searched_at: datetime | None
    cached: bool
    offers: list[OfferOut]
    warnings: list[SupplierWarningOut]
    retry_after: int | None
    error_message: str | None
    provider_request_id: str | None


class SearchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    trip_id: uuid.UUID
    category: Category
    origin: str | None
    starts_on: date
    ends_on: date
    travelers: int
    results: list[ResultGroupOut]
