"""`TravelProvider` over HTTP, implementing `openAPI.json`."""

import time
from decimal import Decimal
from typing import Any
from urllib.parse import quote

import httpx
import structlog
from pydantic import BaseModel, ValidationError

from app.core.money import Currency
from app.provider import contract
from app.provider.interface import (
    Category,
    Offer,
    ProviderBadRequest,
    ProviderError,
    ProviderNotFound,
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
OFFER_PATH = "/offers"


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

    async def _call(
        self, operation: str, method: str, path: str, *, json: Any = None, **log: Any
    ) -> bytes:
        """Returns the body of a 200 answer; anything else raises a `ProviderError`."""
        started = time.perf_counter()
        status_code: int | None = None
        request_id: str | None = None
        try:
            response = await self._client.request(method, path, json=json)
            status_code = response.status_code
            if response.status_code != httpx.codes.OK:
                error = _error_for(response)
                request_id = error.request_id
                raise error
            return response.content
        except httpx.TimeoutException as exc:
            raise ProviderTimeout("The provider did not answer in time.") from exc
        except httpx.HTTPError as exc:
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
    if response.status_code == httpx.codes.NOT_FOUND:
        return ProviderNotFound(message, request_id)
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
