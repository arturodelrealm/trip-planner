"""In-memory `TravelProvider` for tests: answers from configured outcomes or errors."""

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from app.core.money import Currency
from app.provider.contract import Code1 as ProviderErrorCode
from app.provider.interface import (
    BookingRequest,
    Offer,
    ProviderBooking,
    ProviderBookingConflict,
    ProviderBookingStatus,
    ProviderError,
    ProviderNotFound,
    ProviderOfferChanged,
    ProviderOfferUnavailable,
    ProviderOutcomeUnknown,
    SearchOutcome,
    SearchQuery,
    SupplierWarning,
    SupplierWarningCode,
)

SEARCHED_AT = datetime(2030, 6, 1, 12, 0, tzinfo=UTC)
BOOKED_AT = SEARCHED_AT + timedelta(minutes=5)
FAKE_REQUEST_ID = "fake-request"
SUPPLIER_DECLINED = "SUPPLIER_DECLINED"


class BookingOperation(StrEnum):
    CREATE = "create_booking"
    GET = "get_booking"
    GET_BY_REFERENCE = "get_booking_by_reference"


def make_offer(
    query: SearchQuery, *, offer_id: str = "fake-offer-1", price: str = "420.00"
) -> Offer:
    starts_at = datetime.combine(query.starts_on, datetime.min.time(), tzinfo=UTC)
    return Offer(
        id=offer_id,
        provider_id="fake-supplier",
        category=query.category,
        title="Fake option",
        description="An option made up for tests.",
        destination=query.destination,
        origin=query.origin,
        starts_at=starts_at + timedelta(hours=15),
        ends_at=starts_at + timedelta(days=1, hours=11),
        travelers=query.travelers,
        price=Decimal(price),
        currency=Currency.USD,
        revision="rev-1",
        available=True,
        valid_until=SEARCHED_AT + timedelta(minutes=15),
        restrictions=("Non-refundable simulated booking",),
    )


@dataclass
class FakeTravelProvider:
    """Without configuration a search is complete with one offer. `outcomes` and `errors`
    are keyed by destination; `partial_destinations` answer with one supplier warning.
    `get_offer` answers from `offers`, which every search fills, or raises the error in
    `offer_errors`; tests change an entry of `offers` to model changed terms."""

    outcomes: dict[str, SearchOutcome] = field(default_factory=dict)
    errors: dict[str, ProviderError] = field(default_factory=dict)
    empty_destinations: set[str] = field(default_factory=set)
    partial_destinations: set[str] = field(default_factory=set)
    queries: list[SearchQuery] = field(default_factory=list)
    offers: dict[str, Offer] = field(default_factory=dict)
    offer_errors: dict[str, ProviderError] = field(default_factory=dict)
    offer_requests: list[str] = field(default_factory=list)
    # Bookings follow the contract's order: key, then reference, then current terms.
    # `booking_errors` are one-shot errors per operation, raised in order. A queued
    # `ProviderOutcomeUnknown` on create is raised after the booking is stored, which
    # models a lost response. `hidden_references` answer `ProviderNotFound` by reference
    # although the booking exists, like an in-flight create the provider does not show yet.
    booking_outcome: ProviderBookingStatus = ProviderBookingStatus.CONFIRMED
    booking_requests: list[BookingRequest] = field(default_factory=list)
    booking_errors: dict[BookingOperation, list[ProviderError]] = field(default_factory=dict)
    hidden_references: set[str] = field(default_factory=set)
    bookings: dict[str, ProviderBooking] = field(default_factory=dict)
    _requests_by_key: dict[str, BookingRequest] = field(default_factory=dict)
    _booking_by_key: dict[str, str] = field(default_factory=dict)
    _booking_by_reference: dict[str, str] = field(default_factory=dict)

    async def create_booking(self, request: BookingRequest) -> ProviderBooking:
        self.booking_requests.append(request)
        error = self._next_error(BookingOperation.CREATE)
        if error is not None and not isinstance(error, ProviderOutcomeUnknown):
            raise error
        booking = self._create_booking(request)
        if error is not None:
            raise error
        return booking

    async def get_booking(self, booking_id: str) -> ProviderBooking:
        error = self._next_error(BookingOperation.GET)
        if error is not None:
            raise error
        if booking_id not in self.bookings:
            raise ProviderNotFound("No visible booking exists for this id.", FAKE_REQUEST_ID)
        return self.bookings[booking_id]

    async def get_booking_by_reference(self, client_reference: str) -> ProviderBooking:
        error = self._next_error(BookingOperation.GET_BY_REFERENCE)
        if error is not None:
            raise error
        booking_id = self._booking_by_reference.get(client_reference)
        if booking_id is None or client_reference in self.hidden_references:
            raise ProviderNotFound("No visible booking exists for this reference.", FAKE_REQUEST_ID)
        return self.bookings[booking_id]

    def set_booking_status(
        self,
        booking_id: str,
        status: ProviderBookingStatus,
        *,
        failure_code: str | None = None,
        failure_message: str | None = None,
    ) -> None:
        self.bookings[booking_id] = replace(
            self.bookings[booking_id],
            status=status,
            failure_code=failure_code,
            failure_message=failure_message,
        )

    def _next_error(self, operation: BookingOperation) -> ProviderError | None:
        queued = self.booking_errors.get(operation)
        return queued.pop(0) if queued else None

    def _create_booking(self, request: BookingRequest) -> ProviderBooking:
        key = request.idempotency_key
        if key in self._requests_by_key:
            if self._requests_by_key[key] != request:
                raise ProviderBookingConflict(
                    ProviderErrorCode.IDEMPOTENCY_CONFLICT,
                    "This Idempotency-Key was used with a different request body.",
                    FAKE_REQUEST_ID,
                )
            return self.bookings[self._booking_by_key[key]]
        if request.client_reference in self._booking_by_reference:
            raise ProviderBookingConflict(
                ProviderErrorCode.REFERENCE_CONFLICT,
                "This clientReference already belongs to an accepted booking.",
                FAKE_REQUEST_ID,
            )
        offer = self.offers.get(request.offer_id)
        if offer is None:
            raise ProviderNotFound("No visible offer exists for this id.", FAKE_REQUEST_ID)
        if not offer.available:
            raise ProviderOfferUnavailable(
                ProviderErrorCode.OFFER_UNAVAILABLE,
                "The offer is no longer available.",
                FAKE_REQUEST_ID,
            )
        if offer.revision != request.expected_revision or offer.price != request.expected_price:
            raise ProviderOfferChanged(
                ProviderErrorCode.OFFER_CHANGED,
                "Price or quote revision changed; review the latest offer.",
                FAKE_REQUEST_ID,
            )
        failed = self.booking_outcome == ProviderBookingStatus.FAILED
        booking = ProviderBooking(
            id=f"fake-booking-{len(self.bookings) + 1}",
            client_reference=request.client_reference,
            status=self.booking_outcome,
            offer=offer,
            created_at=BOOKED_AT,
            updated_at=BOOKED_AT,
            failure_code=SUPPLIER_DECLINED if failed else None,
            failure_message="The supplier could not confirm this booking." if failed else None,
        )
        self.bookings[booking.id] = booking
        self._requests_by_key[key] = request
        self._booking_by_key[key] = booking.id
        self._booking_by_reference[request.client_reference] = booking.id
        return booking

    async def get_offer(self, offer_id: str) -> Offer:
        self.offer_requests.append(offer_id)
        if offer_id in self.offer_errors:
            raise self.offer_errors[offer_id]
        if offer_id not in self.offers:
            raise ProviderNotFound("No visible offer exists for this id.", FAKE_REQUEST_ID)
        return self.offers[offer_id]

    async def search(self, query: SearchQuery) -> SearchOutcome:
        outcome = await self._search(query)
        self.offers.update((offer.id, offer) for offer in outcome.offers)
        return outcome

    async def _search(self, query: SearchQuery) -> SearchOutcome:
        self.queries.append(query)
        if query.destination in self.errors:
            raise self.errors[query.destination]
        if query.destination in self.outcomes:
            return self.outcomes[query.destination]
        if query.destination in self.empty_destinations:
            return SearchOutcome(offers=(), partial=False, warnings=(), searched_at=SEARCHED_AT)
        partial = query.destination in self.partial_destinations
        warnings = (
            (
                SupplierWarning(
                    provider_id="slow-supplier",
                    code=SupplierWarningCode.PROVIDER_TIMEOUT,
                    message="The supplier did not answer in time.",
                ),
            )
            if partial
            else ()
        )
        return SearchOutcome(
            offers=(make_offer(query),), partial=partial, warnings=warnings, searched_at=SEARCHED_AT
        )
