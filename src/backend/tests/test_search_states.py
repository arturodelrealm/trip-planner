"""Search through the API against the real provider mock: each result state is reported
distinctly, prices are the provider's totals, and freshness is always present."""

from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.provider.factory import build_travel_provider, get_travel_provider
from app.provider.interface import (
    ProviderRateLimited,
    ProviderUnavailable,
    SearchOutcome,
    SupplierWarning,
    SupplierWarningCode,
)
from app.search.constants import SearchStatus
from tests.conftest import (
    PROVIDER_TEST_BASE_URL,
    PROVIDER_TOKEN,
    TEST_DATABASE_URL,
    FrozenClock,
    MockControl,
    auth_headers,
    make_settings,
    trip_payload,
)
from tests.fake_provider import SEARCHED_AT, FakeTravelProvider

ATACAMA = "San Pedro de Atacama"
VALPARAISO = "Valparaíso"


@pytest.fixture
async def headers(demo_users: None, client: httpx.AsyncClient) -> dict[str, str]:
    return await auth_headers(client, "organizer")


@pytest.fixture
async def trip_id(client: httpx.AsyncClient, headers: dict[str, str]) -> str:
    response = await client.post(
        "/trips",
        json=trip_payload(
            destinations=[ATACAMA, VALPARAISO],
            starts_on="2031-01-10",
            ends_on="2031-01-14",
            travelers=3,
        ),
        headers=headers,
    )
    assert response.status_code == 201, response.text
    trip_id: str = response.json()["id"]
    return trip_id


async def _search(
    client: httpx.AsyncClient, trip_id: str, headers: dict[str, str], **body: Any
) -> dict[str, Any]:
    response = await client.post(f"/trips/{trip_id}/search", json=body, headers=headers)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def _raw_provider_search(body: dict[str, Any]) -> dict[str, Any]:
    async with httpx.AsyncClient(
        base_url=f"{PROVIDER_TEST_BASE_URL}/v1",
        headers={"Authorization": f"Bearer {PROVIDER_TOKEN}"},
    ) as raw_client:
        response = await raw_client.post("/offers/search", json=body)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def test_complete_search_defaults_to_the_trip_and_shows_freshness(
    client: httpx.AsyncClient, trip_id: str, headers: dict[str, str], mock_control: MockControl
) -> None:
    body = await _search(client, trip_id, headers, category="accommodation", destination=ATACAMA)

    assert body["trip_id"] == trip_id
    assert (body["starts_on"], body["ends_on"], body["travelers"]) == (
        "2031-01-10",
        "2031-01-14",
        3,
    )
    [group] = body["results"]
    assert group["status"] == SearchStatus.COMPLETE
    assert group["searched_at"]
    assert group["cached"] is False
    assert group["warnings"] == []
    assert group["offers"]
    for offer in group["offers"]:
        assert offer["valid_until"]
        assert offer["currency"] == "USD"
        assert offer["travelers"] == 3
        assert {"starts_at", "ends_at", "available", "restrictions"} <= offer.keys()


async def test_prices_are_returned_exactly_as_the_provider_sent_them(
    client: httpx.AsyncClient, trip_id: str, headers: dict[str, str], mock_control: MockControl
) -> None:
    body = await _search(client, trip_id, headers, category="accommodation", destination=ATACAMA)
    raw = await _raw_provider_search(
        {
            "category": "accommodation",
            "destination": ATACAMA,
            "startsOn": "2031-01-10",
            "endsOn": "2031-01-14",
            "travelers": 3,
        }
    )

    [group] = body["results"]
    assert {offer["id"]: offer["price"] for offer in group["offers"]} == {
        offer["id"]: offer["price"]["amount"] for offer in raw["offers"]
    }


async def test_partial_search_keeps_offers_and_lists_the_failed_supplier(
    client: httpx.AsyncClient, trip_id: str, headers: dict[str, str], mock_control: MockControl
) -> None:
    body = await _search(
        client, trip_id, headers, category="transport", destination=VALPARAISO, origin="Santiago"
    )

    [group] = body["results"]
    assert group["status"] == SearchStatus.PARTIAL
    assert group["offers"]
    assert [(w["provider_id"], w["code"]) for w in group["warnings"]] == [
        ("ruta-sur-buses", "PROVIDER_TIMEOUT")
    ]
    assert body["origin"] == "Santiago"


async def test_search_without_matches_is_empty(
    client: httpx.AsyncClient, trip_id: str, headers: dict[str, str], mock_control: MockControl
) -> None:
    body = await _search(client, trip_id, headers, category="activity", destination="Santiago")

    [group] = body["results"]
    assert group["status"] == SearchStatus.EMPTY
    assert group["offers"] == []
    assert group["searched_at"]


async def test_unavailable_provider_is_a_failed_search_not_an_empty_one(
    client: httpx.AsyncClient, trip_id: str, headers: dict[str, str], mock_control: MockControl
) -> None:
    await mock_control.call("POST", "failure", {"mode": "unavailable"})

    body = await _search(client, trip_id, headers, category="accommodation")

    assert [g["status"] for g in body["results"]] == [SearchStatus.FAILED] * 2
    for group in body["results"]:
        assert group["offers"] == []
        assert group["searched_at"] is None
        assert group["error_message"]
        assert group["provider_request_id"]
        assert group["retry_after"] is None


async def test_rate_limited_search_fails_with_retry_after(
    client: httpx.AsyncClient, trip_id: str, headers: dict[str, str], mock_control: MockControl
) -> None:
    await mock_control.call("POST", "suppliers/altiplano-lodges", {"behavior": "rate_limited"})

    body = await _search(client, trip_id, headers, category="accommodation")

    atacama, valparaiso = body["results"]
    assert atacama["destination"] == ATACAMA
    assert atacama["status"] == SearchStatus.FAILED
    assert atacama["retry_after"] == 5
    # Valparaíso has another supplier, so its results stay usable.
    assert valparaiso["status"] == SearchStatus.COMPLETE
    assert valparaiso["offers"]


async def test_provider_timeout_is_a_failed_search(
    app: FastAPI,
    client: httpx.AsyncClient,
    trip_id: str,
    headers: dict[str, str],
    mock_control: MockControl,
) -> None:
    impatient, close = build_travel_provider(
        make_settings(TEST_DATABASE_URL, provider_read_timeout_seconds=0.2)
    )
    app.dependency_overrides[get_travel_provider] = lambda: impatient
    try:
        body = await _search(
            client,
            trip_id,
            headers,
            category="transport",
            destination=VALPARAISO,
            origin="Santiago",
        )
    finally:
        await close()

    [group] = body["results"]
    assert group["status"] == SearchStatus.FAILED
    assert group["offers"] == []


@pytest.fixture
def fake(app: FastAPI) -> FakeTravelProvider:
    provider = FakeTravelProvider()
    app.dependency_overrides[get_travel_provider] = lambda: provider
    return provider


async def test_one_failed_destination_does_not_hide_the_others(
    client: httpx.AsyncClient, trip_id: str, headers: dict[str, str], fake: FakeTravelProvider
) -> None:
    fake.errors[VALPARAISO] = ProviderUnavailable("Down.", "req-1")

    body = await _search(client, trip_id, headers, category="activity")

    statuses = {g["destination"]: g["status"] for g in body["results"]}
    assert statuses == {ATACAMA: SearchStatus.COMPLETE, VALPARAISO: SearchStatus.FAILED}
    assert {q.destination for q in fake.queries} == {ATACAMA, VALPARAISO}


async def test_partial_without_offers_is_still_partial(
    client: httpx.AsyncClient, trip_id: str, headers: dict[str, str], fake: FakeTravelProvider
) -> None:
    fake.outcomes[ATACAMA] = SearchOutcome(
        offers=(),
        partial=True,
        warnings=(
            SupplierWarning("desierto-tours", SupplierWarningCode.PROVIDER_UNAVAILABLE, "Down."),
        ),
        searched_at=SEARCHED_AT,
    )

    body = await _search(client, trip_id, headers, category="activity", destination=ATACAMA)

    [group] = body["results"]
    assert group["status"] == SearchStatus.PARTIAL
    assert group["warnings"]


async def test_overrides_replace_the_trip_defaults(
    client: httpx.AsyncClient, trip_id: str, headers: dict[str, str], fake: FakeTravelProvider
) -> None:
    body = await _search(
        client,
        trip_id,
        headers,
        category="accommodation",
        destination="Puerto Natales",
        starts_on="2031-02-01",
        ends_on="2031-02-03",
        travelers=2,
        origin="Santiago",
    )

    [query] = fake.queries
    assert (query.destination, str(query.starts_on), str(query.ends_on), query.travelers) == (
        "Puerto Natales",
        "2031-02-01",
        "2031-02-03",
        2,
    )
    # Origin only applies to transport.
    assert query.origin is None
    assert body["origin"] is None


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"category": "transport"}, "body.origin"),
        ({"category": "activity", "starts_on": "2031-01-20"}, "body.ends_on"),
        ({"category": "activity", "travelers": 0}, "body.travelers"),
        ({"category": "flights"}, "body.category"),
        ({"category": "activity", "destination": "  "}, "body.destination"),
    ],
)
async def test_invalid_searches_are_refused_without_calling_the_provider(
    client: httpx.AsyncClient,
    trip_id: str,
    headers: dict[str, str],
    fake: FakeTravelProvider,
    body: dict[str, Any],
    field: str,
) -> None:
    response = await client.post(f"/trips/{trip_id}/search", json=body, headers=headers)

    assert response.status_code == 422, response.text
    assert field in [f["field"] for f in response.json()["details"]["fields"]]
    assert fake.queries == []


async def test_repeated_search_is_served_from_the_cache_with_its_age(
    client: httpx.AsyncClient,
    trip_id: str,
    headers: dict[str, str],
    fake: FakeTravelProvider,
    clock: FrozenClock,
) -> None:
    first = await _search(client, trip_id, headers, category="activity", destination=ATACAMA)
    clock.advance(timedelta(seconds=59))
    # Same query with different casing: the provider matches names ignoring case.
    second = await _search(
        client, trip_id, headers, category="activity", destination=ATACAMA.upper()
    )

    assert len(fake.queries) == 1
    [first_group], [second_group] = first["results"], second["results"]
    assert (first_group["cached"], second_group["cached"]) == (False, True)
    assert second_group["searched_at"] == first_group["searched_at"]

    clock.advance(timedelta(seconds=1))
    third = await _search(client, trip_id, headers, category="activity", destination=ATACAMA)

    assert len(fake.queries) == 2
    assert third["results"][0]["cached"] is False


async def test_failures_are_never_cached(
    client: httpx.AsyncClient, trip_id: str, headers: dict[str, str], fake: FakeTravelProvider
) -> None:
    fake.errors[ATACAMA] = ProviderRateLimited("Slow down.", "req-1", 5)
    await _search(client, trip_id, headers, category="activity", destination=ATACAMA)
    del fake.errors[ATACAMA]

    body = await _search(client, trip_id, headers, category="activity", destination=ATACAMA)

    assert len(fake.queries) == 2
    assert body["results"][0]["status"] == SearchStatus.COMPLETE


async def test_different_queries_do_not_share_a_cache_entry(
    client: httpx.AsyncClient, trip_id: str, headers: dict[str, str], fake: FakeTravelProvider
) -> None:
    await _search(client, trip_id, headers, category="activity", destination=ATACAMA)
    await _search(client, trip_id, headers, category="activity", destination=ATACAMA, travelers=2)
    await _search(client, trip_id, headers, category="accommodation", destination=ATACAMA)

    assert len(fake.queries) == 3
