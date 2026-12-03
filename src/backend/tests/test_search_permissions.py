"""Every participant can search a trip; nobody else learns it exists."""

import uuid

import httpx
import pytest
from fastapi import FastAPI

from app.core.errors import ErrorCode
from app.provider.factory import get_travel_provider
from tests.conftest import SharedTrip, auth_headers
from tests.fake_provider import FakeTravelProvider


@pytest.fixture
def fake(app: FastAPI) -> FakeTravelProvider:
    provider = FakeTravelProvider()
    app.dependency_overrides[get_travel_provider] = lambda: provider
    return provider


@pytest.mark.parametrize("username", ["organizer", "editor", "viewer"])
async def test_every_participant_can_search(
    client: httpx.AsyncClient, shared_trip: SharedTrip, fake: FakeTravelProvider, username: str
) -> None:
    response = await client.post(
        f"/trips/{shared_trip.id}/search",
        json={"category": "activity"},
        headers=await auth_headers(client, username),
    )

    assert response.status_code == 200, response.text
    assert [g["destination"] for g in response.json()["results"]] == ["Lisbon", "Porto"]


async def test_nonparticipant_gets_the_same_404_as_an_unknown_trip_and_no_search_runs(
    client: httpx.AsyncClient, shared_trip: SharedTrip, fake: FakeTravelProvider
) -> None:
    headers = await auth_headers(client, "outsider")

    response = await client.post(
        f"/trips/{shared_trip.id}/search", json={"category": "activity"}, headers=headers
    )
    unknown = await client.post(
        f"/trips/{uuid.uuid4()}/search", json={"category": "activity"}, headers=headers
    )

    assert response.status_code == unknown.status_code == 404
    assert response.json()["code"] == ErrorCode.NOT_FOUND
    assert response.json() | {"request_id": ""} == unknown.json() | {"request_id": ""}
    assert fake.queries == []


async def test_search_requires_a_session(
    client: httpx.AsyncClient, shared_trip: SharedTrip, fake: FakeTravelProvider
) -> None:
    response = await client.post(f"/trips/{shared_trip.id}/search", json={"category": "activity"})

    assert response.status_code == 401
    assert fake.queries == []
