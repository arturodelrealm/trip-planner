from typing import Annotated

from fastapi import Depends, Header, Request

from provider_mock.contract import Code1 as ErrorCode
from provider_mock.errors import ProviderError
from provider_mock.settings import Settings


def require_caller(request: Request, authorization: Annotated[str | None, Header()] = None) -> str:
    """The bearer token is the caller identity: bookings, references, and idempotency
    keys are scoped to it."""
    settings: Settings = request.app.state.settings
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or token.strip() not in settings.token_set:
        raise ProviderError(
            401, ErrorCode.UNAUTHORIZED, "The provider token is missing or invalid."
        )
    return token.strip()


Caller = Annotated[str, Depends(require_caller)]
