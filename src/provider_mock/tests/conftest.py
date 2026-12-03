import os
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from provider_mock.db import create_database_if_missing, prepare_database
from provider_mock.main import create_app
from provider_mock.settings import Settings

TEST_DATABASE_URL = os.environ.get(
    "MOCK_TEST_DATABASE_URL",
    "postgresql+asyncpg://travel:travel@localhost:5442/provider_mock_test",
)
TOKEN = "travel-demo-token"
OTHER_TOKEN = "other-demo-token"

# A summer window (UTC-3 in Santiago), well in the future.
STARTS_ON = "2031-01-10"
ENDS_ON = "2031-01-13"


@pytest.fixture(scope="session")
async def database_url() -> str:
    await create_database_if_missing(TEST_DATABASE_URL)
    return TEST_DATABASE_URL


def make_settings(database_url: str, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": database_url,
        "supplier_timeout_seconds": 0,
        "lost_response_delay_seconds": 0.5,
        **overrides,
    }
    return Settings(**values)


async def start_app(settings: Settings) -> FastAPI:
    app = create_app(settings)
    # httpx's ASGI transport does not run the lifespan, so prepare the schema here.
    await prepare_database(app.state.engine)
    return app


def client_for(app: FastAPI, token: str | None = TOKEN) -> httpx.AsyncClient:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://mock", headers=headers
    )


@pytest.fixture
async def app(database_url: str) -> AsyncIterator[FastAPI]:
    app = await start_app(make_settings(database_url))
    async with client_for(app, None) as anonymous:
        (await anonymous.post("/_control/reset")).raise_for_status()
    yield app
    await app.state.engine.dispose()


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with client_for(app) as c:
        yield c


async def search(client: httpx.AsyncClient, **overrides: Any) -> httpx.Response:
    body: dict[str, Any] = {
        "category": "accommodation",
        "destination": "San Pedro de Atacama",
        "startsOn": STARTS_ON,
        "endsOn": ENDS_ON,
        "travelers": 2,
        **overrides,
    }
    return await client.post("/v1/offers/search", json=body)


async def find_offer(
    client: httpx.AsyncClient, template_id: str, **search_overrides: Any
) -> dict[str, Any]:
    response = await search(client, **search_overrides)
    response.raise_for_status()
    offer: dict[str, Any] = next(
        o for o in response.json()["offers"] if o["id"].startswith(f"{template_id}-")
    )
    return offer


def booking_body(offer: dict[str, Any], reference: str = "trip-1-item-1") -> dict[str, Any]:
    return {
        "clientReference": reference,
        "offerId": offer["id"],
        "expectedOfferRevision": offer["revision"],
        "expectedPrice": offer["price"],
    }


async def book(
    client: httpx.AsyncClient, body: dict[str, Any], key: str = "key-1"
) -> httpx.Response:
    return await client.post("/v1/bookings", json=body, headers={"Idempotency-Key": key})


async def advance_clock(client: httpx.AsyncClient, minutes: float) -> None:
    (await client.post("/_control/clock", json={"advanceMinutes": minutes})).raise_for_status()
