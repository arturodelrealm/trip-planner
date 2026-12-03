import re
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from tests.conftest import client_for, search

AMOUNT = re.compile(r"^(0|[1-9][0-9]*)\.[0-9]{2}$")


async def test_complete_search_returns_offers_that_fit_the_party_and_window(
    client: httpx.AsyncClient,
) -> None:
    response = await search(client, destination="san pedro de atacama")  # case-insensitive
    assert response.status_code == 200
    body = response.json()
    assert body["partial"] is False and body["warnings"] == []
    assert body["offers"]
    for offer in body["offers"]:
        assert offer["travelers"] == 2
        assert offer["startsAt"].startswith("2031-01-10")
        assert offer["endsAt"][:10] <= "2031-01-13"
        assert AMOUNT.match(offer["price"]["amount"]) and offer["price"]["currency"] == "USD"
        assert offer["validUntil"] > body["searchedAt"]


async def test_failing_supplier_makes_only_its_route_partial(client: httpx.AsyncClient) -> None:
    response = await search(
        client, category="transport", origin="Santiago", destination="Valparaíso"
    )
    assert response.status_code == 200
    body = response.json()
    assert body["partial"] is True
    assert body["warnings"] == [
        {
            "providerId": "ruta-sur-buses",
            "code": "PROVIDER_TIMEOUT",
            "message": "The supplier did not respond in time.",
        }
    ]
    assert {o["providerId"] for o in body["offers"]} == {"costa-express", "litoral-buses"}

    other_route = await search(
        client, category="transport", origin="Santiago", destination="San Pedro de Atacama"
    )
    assert other_route.json()["partial"] is False


async def test_search_without_matches_is_complete_and_empty(client: httpx.AsyncClient) -> None:
    response = await search(client, category="activity", destination="Santiago")
    assert response.status_code == 200
    assert response.json()["offers"] == []
    assert response.json()["partial"] is False


async def test_search_where_every_queried_supplier_fails_is_503(client: httpx.AsyncClient) -> None:
    response = await search(
        client,
        category="transport",
        origin="Santiago",
        destination="Valparaíso",
        providerId="ruta-sur-buses",
    )
    assert response.status_code == 503
    assert response.json()["code"] == "PROVIDER_UNAVAILABLE"
    assert response.json()["requestId"]


async def test_rate_limited_single_supplier_query_is_429_with_retry_after(
    client: httpx.AsyncClient,
) -> None:
    await client.post("/_control/suppliers/altiplano-lodges", json={"behavior": "rate_limited"})
    # altiplano-lodges is the only accommodation supplier in San Pedro de Atacama, so the
    # search without providerId queries it alone too.
    for overrides in ({"providerId": "altiplano-lodges"}, {}):
        response = await search(client, **overrides)
        assert response.status_code == 429, overrides
        assert response.json()["code"] == "RATE_LIMITED"
        assert int(response.headers["Retry-After"]) > 0


async def test_invalid_searches_are_400_with_the_contract_error_shape(
    client: httpx.AsyncClient,
) -> None:
    cases: list[dict[str, Any]] = [
        {"providerId": "no-such-supplier"},
        {"startsOn": "2031-01-13", "endsOn": "2031-01-10"},
        {"category": "transport", "destination": "Valparaíso"},  # transport without origin
        {"travelers": 0},
        {"unexpected": True},
    ]
    for overrides in cases:
        response = await search(client, **overrides)
        assert response.status_code == 400, overrides
        assert response.json()["code"] == "BAD_REQUEST"
        assert set(response.json()) >= {"code", "message", "requestId"}


async def test_missing_or_unknown_token_is_401(app: FastAPI) -> None:
    for token in (None, "not-a-demo-token"):
        async with client_for(app, token) as c:
            response = await search(c)
        assert response.status_code == 401
        assert response.json()["code"] == "UNAUTHORIZED"


async def test_repeated_search_returns_the_same_offers_and_revisions(
    client: httpx.AsyncClient,
) -> None:
    first = (await search(client)).json()["offers"]
    second = (await search(client)).json()["offers"]
    assert [(o["id"], o["revision"]) for o in first] == [(o["id"], o["revision"]) for o in second]


async def test_location_names_match_ignoring_case_and_accents(client: httpx.AsyncClient) -> None:
    exact = await search(client, category="transport", origin="Santiago", destination="Valparaíso")
    loose = await search(client, category="transport", origin="SANTIAGO", destination="valparaiso")
    assert loose.status_code == 200
    assert [o["id"] for o in loose.json()["offers"]] == [o["id"] for o in exact.json()["offers"]]
    assert {o["destination"] for o in loose.json()["offers"]} == {"Valparaíso"}


@pytest.mark.parametrize(
    ("category", "destination", "origin"),
    [
        ("transport", "Valparaíso", "Santiago"),
        ("transport", "San Pedro de Atacama", "Santiago"),
        ("transport", "Puerto Natales", "Santiago"),
        ("accommodation", "Santiago", None),
        ("accommodation", "Valparaíso", None),
        ("accommodation", "San Pedro de Atacama", None),
        ("accommodation", "Puerto Natales", None),
        ("activity", "Valparaíso", None),
        ("activity", "San Pedro de Atacama", None),
        ("activity", "Puerto Natales", None),
    ],
)
async def test_each_stocked_destination_offers_several_options_to_compare(
    client: httpx.AsyncClient, category: str, destination: str, origin: str | None
) -> None:
    route = {"origin": origin} if origin else {}
    response = await search(client, category=category, destination=destination, **route)
    offers = response.json()["offers"]
    assert len(offers) >= 3
    assert len({o["price"]["amount"] for o in offers}) == len(offers)


async def test_stays_in_atacama_and_valparaiso_each_come_from_a_single_supplier(
    client: httpx.AsyncClient,
) -> None:
    # Rate limiting that one supplier must fail the whole search with 429, and
    # applications rely on the other destination's stays staying available meanwhile.
    for destination, supplier in (
        ("San Pedro de Atacama", "altiplano-lodges"),
        ("Valparaíso", "cordillera-stays"),
    ):
        offers = (await search(client, destination=destination)).json()["offers"]
        assert {o["providerId"] for o in offers} == {supplier}
