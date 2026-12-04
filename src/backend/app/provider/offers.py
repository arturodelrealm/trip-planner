"""Reading an offer's live terms for a user action, with provider failures turned into the
API's errors. Shared by every feature that must act on current terms, never on a cache."""

from fastapi import status

from app.core.errors import AppError, ErrorCode
from app.provider.interface import (
    Offer,
    ProviderError,
    ProviderNotFound,
    ProviderRateLimited,
    ProviderUnavailable,
    TravelProvider,
)


async def current_offer(
    provider: TravelProvider, offer_id: str, *, unavailable_message: str
) -> Offer:
    """`unavailable_message` tells the user what did not happen because the provider could
    not answer."""
    try:
        return await provider.get_offer(offer_id)
    except ProviderNotFound as exc:
        raise AppError(
            ErrorCode.OFFER_NOT_FOUND,
            "The provider no longer offers this option.",
            status.HTTP_404_NOT_FOUND,
            details={"provider_request_id": exc.request_id},
        ) from exc
    except ProviderError as exc:
        retry_after = (
            exc.retry_after if isinstance(exc, ProviderRateLimited | ProviderUnavailable) else None
        )
        raise AppError(
            ErrorCode.PROVIDER_UNAVAILABLE,
            unavailable_message,
            status.HTTP_503_SERVICE_UNAVAILABLE,
            details={"provider_request_id": exc.request_id},
            headers={"Retry-After": str(retry_after)} if retry_after is not None else None,
        ) from exc
