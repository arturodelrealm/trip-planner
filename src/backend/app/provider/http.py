"""`TravelProvider` over HTTP, implementing `openAPI.json`."""

import time
from decimal import Decimal
from typing import Any
from urllib.parse import quote

import httpx
import structlog
from pydantic import BaseModel, ValidationError

from app.core.money import CENT, Currency
from app.provider import contract
from app.provider.interface import (
    BookingRequest,
    Category,
    Offer,
    ProviderBadRequest,
    ProviderBooking,
    ProviderBookingConflict,
    ProviderBookingStatus,
    ProviderError,
    ProviderNotFound,
    ProviderOfferChanged,
    ProviderOfferUnavailable,
    ProviderOutcomeUnknown,
    ProviderRateLimited,
    ProviderTimeout,
    ProviderUnauthorized,
    ProviderUnavailable,
    SearchOutcome,
    SearchQuery,
    SupplierWarning,
    SupplierWarningCode,
)

logger = structlog.get_logger(__name__)

SEARCH_PATH = "/offers/search"
OFFER_PATH = "/offers"
BOOKINGS_PATH = "/bookings"
BOOKING_BY_REFERENCE_PATH = "/bookings/by-reference"


class HttpTravelProvider:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def search(self, query: SearchQuery) -> SearchOutcome:
        body = contract.SearchRequest(
            category=contract.Category(query.category),
            destination=query.destination,
            origin=query.origin,
            startsOn=query.starts_on,
            endsOn=query.ends_on,
            travelers=query.travelers,
            providerId=None,
        )
        content = await self._call(
            "search",
            "POST",
            SEARCH_PATH,
            json=body.model_dump(mode="json", exclude_none=True),
            category=query.category,
        )
        return _outcome(_parse(contract.SearchResponse, content))

    async def get_offer(self, offer_id: str) -> Offer:
        # Encoded as one path segment, so an id can never reach another provider endpoint.
        path = f"{OFFER_PATH}/{quote(offer_id, safe='')}"
        content = await self._call("get_offer", "GET", path, offer_id=offer_id)
        return _offer(_parse(contract.Offer, content))

    async def create_booking(self, request: BookingRequest) -> ProviderBooking:
        body = contract.CreateBookingRequest(
            clientReference=request.client_reference,
            offerId=request.offer_id,
            expectedOfferRevision=request.expected_revision,
            expectedPrice=contract.Money(
                amount=str(request.expected_price.quantize(CENT)),
                currency=contract.Currency(Currency.USD),
            ),
        )
        # 200 is a replay of the same request, 201 a new booking; callers treat them alike.
        content = await self._call(
            "create_booking",
            "POST",
            BOOKINGS_PATH,
            json=body.model_dump(mode="json"),
            headers={"Idempotency-Key": request.idempotency_key},
            accepted=(httpx.codes.OK, httpx.codes.CREATED),
            creates=True,
            client_reference=request.client_reference,
        )
        try:
            booking = contract.Booking.model_validate_json(content)
        except ValidationError as exc:
            raise ProviderOutcomeUnknown(
                "The provider accepted the booking request with an unreadable response."
            ) from exc
        return _booking(booking)

    async def get_booking(self, booking_id: str) -> ProviderBooking:
        path = f"{BOOKINGS_PATH}/{quote(booking_id, safe='')}"
        content = await self._call("get_booking", "GET", path, booking_id=booking_id)
        return _booking(_parse(contract.Booking, content))

    async def get_booking_by_reference(self, client_reference: str) -> ProviderBooking:
        path = f"{BOOKING_BY_REFERENCE_PATH}/{quote(client_reference, safe='')}"
        content = await self._call(
            "get_booking_by_reference", "GET", path, client_reference=client_reference
        )
        return _booking(_parse(contract.Booking, content))

    async def _call(
        self,
        operation: str,
        method: str,
        path: str,
        *,
        json: Any = None,
        headers: dict[str, str] | None = None,
        accepted: tuple[int, ...] = (httpx.codes.OK,),
        creates: bool = False,
        **log: Any,
    ) -> bytes:
        """Returns the body of an accepted answer; anything else raises a `ProviderError`.
        With `creates`, a missing or inconclusive answer raises `ProviderOutcomeUnknown`,
        because the provider may have acted on the request."""
        started = time.perf_counter()
        status_code: int | None = None
        request_id: str | None = None
        try:
            response = await self._client.request(method, path, json=json, headers=headers)
            status_code = response.status_code
            if response.status_code not in accepted:
                error = _error_for(response, creates=creates)
                request_id = error.request_id
                raise error
            return response.content
        except httpx.TimeoutException as exc:
            if creates:
                raise ProviderOutcomeUnknown("The provider did not answer in time.") from exc
            raise ProviderTimeout("The provider did not answer in time.") from exc
        except httpx.HTTPError as exc:
            if creates:
                raise ProviderOutcomeUnknown("The provider's answer was lost.") from exc
            raise ProviderUnavailable("The provider could not be reached.") from exc
        finally:
            logger.info(
                "provider_call",
                operation=operation,
                status_code=status_code,
                provider_request_id=request_id,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
                **log,
            )


def _parse[M: BaseModel](model: type[M], content: bytes) -> M:
    try:
        return model.model_validate_json(content)
    except ValidationError as exc:
        raise ProviderUnavailable("The provider sent an unreadable response.") from exc


def _error_for(response: httpx.Response, *, creates: bool) -> ProviderError:
    code: contract.Code1 | None = None
    try:
        error = contract.Error.model_validate_json(response.content)
        message, request_id, code = error.message, error.requestId, error.code
    except ValidationError:
        message, request_id = f"The provider answered HTTP {response.status_code}.", None
    match response.status_code:
        case httpx.codes.TOO_MANY_REQUESTS:
            return ProviderRateLimited(
                message, request_id, _retry_after(response.headers.get("Retry-After"))
            )
        case httpx.codes.SERVICE_UNAVAILABLE:
            return ProviderUnavailable(
                message, request_id, _retry_after(response.headers.get("Retry-After"))
            )
        case httpx.codes.BAD_REQUEST:
            return ProviderBadRequest(message, request_id)
        case httpx.codes.UNAUTHORIZED:
            return ProviderUnauthorized(message, request_id)
        case httpx.codes.NOT_FOUND:
            return ProviderNotFound(message, request_id)
    if not creates:
        return ProviderUnavailable(message, request_id)
    # Only the documented 409 codes prove that nothing was created.
    if response.status_code == httpx.codes.CONFLICT:
        match code:
            case contract.Code1.OFFER_CHANGED:
                return ProviderOfferChanged(code, message, request_id)
            case contract.Code1.OFFER_UNAVAILABLE:
                return ProviderOfferUnavailable(code, message, request_id)
            case contract.Code1.IDEMPOTENCY_CONFLICT | contract.Code1.REFERENCE_CONFLICT:
                return ProviderBookingConflict(code, message, request_id)
    return ProviderOutcomeUnknown(message, request_id)


def _retry_after(value: str | None) -> int | None:
    """The contract sends seconds; anything else is treated as absent."""
    if value is None or not value.strip().isascii() or not value.strip().isdecimal():
        return None
    return int(value)


def _outcome(response: contract.SearchResponse) -> SearchOutcome:
    return SearchOutcome(
        offers=tuple(_offer(offer) for offer in response.offers),
        partial=response.partial,
        warnings=tuple(
            SupplierWarning(
                provider_id=warning.providerId,
                code=SupplierWarningCode(warning.code),
                message=warning.message,
            )
            for warning in response.warnings
        ),
        searched_at=response.searchedAt,
    )


def _booking(booking: contract.Booking) -> ProviderBooking:
    return ProviderBooking(
        id=booking.id,
        client_reference=booking.clientReference,
        status=ProviderBookingStatus(booking.status),
        offer=_offer(booking.offer),
        created_at=booking.createdAt,
        updated_at=booking.updatedAt,
        failure_code=booking.failure.code if booking.failure else None,
        failure_message=booking.failure.message if booking.failure else None,
    )


def _offer(offer: contract.Offer) -> Offer:
    return Offer(
        id=offer.id,
        provider_id=offer.providerId,
        category=Category(offer.category),
        title=offer.title,
        description=offer.description,
        destination=offer.destination,
        origin=offer.origin,
        starts_at=offer.startsAt,
        ends_at=offer.endsAt,
        travelers=offer.travelers,
        # The amount string has exactly two decimals, so Decimal keeps it exact.
        price=Decimal(offer.price.amount),
        currency=Currency(offer.price.currency),
        revision=offer.revision,
        available=offer.available,
        valid_until=offer.validUntil,
        restrictions=tuple(offer.restrictions or ()),
    )
