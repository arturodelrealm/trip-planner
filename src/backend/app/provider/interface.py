"""The travel provider as the rest of the application sees it.

Only our own types cross this boundary: contract models, HTTP details, and status codes
stay inside the implementation, so another provider is a new implementation and a setting.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from app.core.money import Currency


class Category(StrEnum):
    TRANSPORT = "transport"
    ACCOMMODATION = "accommodation"
    ACTIVITY = "activity"


class SupplierWarningCode(StrEnum):
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    PROVIDER_TIMEOUT = "PROVIDER_TIMEOUT"
    RATE_LIMITED = "RATE_LIMITED"


@dataclass(frozen=True)
class SearchQuery:
    category: Category
    destination: str
    starts_on: date
    ends_on: date
    travelers: int
    origin: str | None = None


@dataclass(frozen=True)
class Offer:
    """A quote, not a booking. `price` is the total for every traveler and the whole
    option; it is never per person or per night."""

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
    price: Decimal
    currency: Currency
    revision: str
    available: bool
    valid_until: datetime
    restrictions: tuple[str, ...]


@dataclass(frozen=True)
class SupplierWarning:
    provider_id: str
    code: SupplierWarningCode
    message: str


@dataclass(frozen=True)
class SearchOutcome:
    """A search that at least one supplier answered. `partial` means some suppliers failed;
    each failure has one warning."""

    offers: tuple[Offer, ...]
    partial: bool
    warnings: tuple[SupplierWarning, ...]
    searched_at: datetime


class ProviderError(Exception):
    """The provider gave no usable answer. `request_id` is the provider's diagnostic id,
    when it sent one."""

    def __init__(self, message: str, request_id: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.request_id = request_id


class ProviderUnavailable(ProviderError):
    pass


class ProviderTimeout(ProviderError):
    pass


class ProviderBadRequest(ProviderError):
    pass


class ProviderNotFound(ProviderError):
    """The provider has no offer with the requested id."""


class ProviderRateLimited(ProviderError):
    def __init__(
        self, message: str, request_id: str | None = None, retry_after: int | None = None
    ) -> None:
        super().__init__(message, request_id)
        self.retry_after = retry_after


class TravelProvider(Protocol):
    async def search(self, query: SearchQuery) -> SearchOutcome:
        """Raises a `ProviderError` subclass when no supplier answered."""
        ...

    async def get_offer(self, offer_id: str) -> Offer:
        """The offer's current terms, which may be unavailable or changed since a search.
        Raises `ProviderNotFound` for an unknown id, another `ProviderError` otherwise."""
        ...
