"""`TravelProvider` over HTTP, implementing `openAPI.json`."""

import time
from decimal import Decimal

import httpx
import structlog
from pydantic import ValidationError

from app.core.money import Currency
from app.provider import contract
from app.provider.interface import (
    Category,
    Offer,
    ProviderBadRequest,
    ProviderError,
    ProviderRateLimited,
    ProviderTimeout,
    ProviderUnavailable,
    SearchOutcome,
    SearchQuery,
    SupplierWarning,
    SupplierWarningCode,
)

logger = structlog.get_logger(__name__)

SEARCH_PATH = "/offers/search"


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
        started = time.perf_counter()
        status_code: int | None = None
        request_id: str | None = None
        try:
            response = await self._client.post(
                SEARCH_PATH, json=body.model_dump(mode="json", exclude_none=True)
            )
            status_code = response.status_code
            if response.status_code != httpx.codes.OK:
                error = _error_for(response)
                request_id = error.request_id
                raise error
            try:
                parsed = contract.SearchResponse.model_validate_json(response.content)
            except ValidationError as exc:
                raise ProviderUnavailable("The provider sent an unreadable response.") from exc
            return _outcome(parsed)
        except httpx.TimeoutException as exc:
            raise ProviderTimeout("The provider did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailable("The provider could not be reached.") from exc
        finally:
            logger.info(
                "provider_call",
                operation="search",
                category=query.category,
                status_code=status_code,
                provider_request_id=request_id,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )


def _error_for(response: httpx.Response) -> ProviderError:
    try:
        error = contract.Error.model_validate_json(response.content)
        message, request_id = error.message, error.requestId
    except ValidationError:
        message, request_id = f"The provider answered HTTP {response.status_code}.", None
    if response.status_code == httpx.codes.TOO_MANY_REQUESTS:
        return ProviderRateLimited(
            message, request_id, _retry_after(response.headers.get("Retry-After"))
        )
    if response.status_code == httpx.codes.BAD_REQUEST:
        return ProviderBadRequest(message, request_id)
    return ProviderUnavailable(message, request_id)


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
