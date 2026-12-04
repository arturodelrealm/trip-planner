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


class ProviderBookingStatus(StrEnum):
    """The provider's outcome for a booking. Whether our request reached it at all is a
    local state, never one of these."""

    PENDING = "pending"
    CONFIRMED = "confirmed"
    FAILED = "failed"


@dataclass(frozen=True)
class BookingRequest:
    """One attempt to book an offer at the terms the user accepted. Retrying an intent
    sends the same request with the same `idempotency_key`."""

    client_reference: str
    idempotency_key: str
    offer_id: str
    expected_revision: str
    expected_price: Decimal


@dataclass(frozen=True)
class ProviderBooking:
    """A booking the provider accepted. `offer` is the provider's immutable snapshot of the
    accepted terms; its `price` is the accepted total."""

    id: str
    client_reference: str
    status: ProviderBookingStatus
    offer: Offer
    created_at: datetime
    updated_at: datetime
    failure_code: str | None
    failure_message: str | None


class ProviderError(Exception):
    """The provider gave no usable answer. `request_id` is the provider's diagnostic id,
    when it sent one."""

    def __init__(self, message: str, request_id: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.request_id = request_id


class ProviderUnavailable(ProviderError):
    """The provider answered that it cannot serve the request now; nothing was created."""

    def __init__(
        self, message: str, request_id: str | None = None, retry_after: int | None = None
    ) -> None:
        super().__init__(message, request_id)
        self.retry_after = retry_after


class ProviderTimeout(ProviderError):
    pass


class ProviderBadRequest(ProviderError):
    pass


class ProviderNotFound(ProviderError):
    """The provider has no offer or booking with the requested id or reference."""


class ProviderUnauthorized(ProviderError):
    """The provider refused our credentials; nothing was processed."""


class ProviderOutcomeUnknown(ProviderError):
    """A booking request may or may not have been processed: no answer, or an answer that
    proves nothing either way. Only reconciliation can tell what happened."""


class ProviderOfferRejected(ProviderError):
    """The provider refused to book because of the offer's current terms; nothing was
    created. `code` is the provider's error code."""

    def __init__(self, code: str, message: str, request_id: str | None = None) -> None:
        super().__init__(message, request_id)
        self.code = code


class ProviderOfferChanged(ProviderOfferRejected):
    """The price, revision, or validity of the quote changed since it was accepted."""


class ProviderOfferUnavailable(ProviderOfferRejected):
    """The offer can no longer be booked."""


class ProviderBookingConflict(ProviderError):
    """The idempotency key or client reference already belongs to a different request.
    `code` is the provider's error code."""

    def __init__(self, code: str, message: str, request_id: str | None = None) -> None:
        super().__init__(message, request_id)
        self.code = code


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

    async def create_booking(self, request: BookingRequest) -> ProviderBooking:
        """Books the offer at the expected terms, or returns the original booking when the
        same request was sent before with the same key. Never retries by itself.

        Raises `ProviderOfferChanged` or `ProviderOfferUnavailable` for terms that no longer
        hold, `ProviderBookingConflict` when the key or reference belongs to another request,
        `ProviderRateLimited` or `ProviderUnavailable` (nothing created, retry later),
        `ProviderBadRequest`, `ProviderNotFound`, `ProviderUnauthorized`, and
        `ProviderOutcomeUnknown` when the request may have been processed."""
        ...

    async def get_booking(self, booking_id: str) -> ProviderBooking:
        """The booking's current state. Raises `ProviderNotFound` for an unknown id,
        `ProviderUnauthorized`, or another `ProviderError`."""
        ...

    async def get_booking_by_reference(self, client_reference: str) -> ProviderBooking:
        """The booking accepted for this reference. Raises `ProviderNotFound` when none is
        visible (an in-flight create may not be visible yet), `ProviderUnauthorized`, or
        another `ProviderError`."""
        ...
