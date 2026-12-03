"""The one place that chooses the `TravelProvider` implementation from settings."""

from collections.abc import Awaitable, Callable
from typing import Annotated

import httpx
from fastapi import Depends, Request

from app.core.config import Settings, TravelProviderKind
from app.provider.http import HttpTravelProvider
from app.provider.interface import TravelProvider


def build_travel_provider(
    settings: Settings,
) -> tuple[TravelProvider, Callable[[], Awaitable[None]]]:
    """Returns the configured provider and the coroutine that releases its resources."""
    match settings.travel_provider:
        case TravelProviderKind.HTTP:
            client = httpx.AsyncClient(
                base_url=settings.provider_base_url,
                headers={"Authorization": f"Bearer {settings.provider_token.get_secret_value()}"},
                timeout=httpx.Timeout(
                    connect=settings.provider_connect_timeout_seconds,
                    read=settings.provider_read_timeout_seconds,
                    write=settings.provider_read_timeout_seconds,
                    pool=settings.provider_connect_timeout_seconds,
                ),
            )
            return HttpTravelProvider(client), client.aclose


def get_travel_provider(request: Request) -> TravelProvider:
    provider: TravelProvider = request.app.state.travel_provider
    return provider


TravelProviderDep = Annotated[TravelProvider, Depends(get_travel_provider)]
