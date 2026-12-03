from decimal import Decimal

import httpx

from tests.conftest import advance_clock, find_offer


async def test_unknown_offer_is_404(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/offers/does-not-exist")
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


async def test_quote_is_stable_until_terms_change(client: httpx.AsyncClient) -> None:
    offer = await find_offer(
        client, "andes-scl-atacama-am", category="transport", origin="Santiago"
    )
    first = (await client.get(f"/v1/offers/{offer['id']}")).json()
    second = (await client.get(f"/v1/offers/{offer['id']}")).json()
    assert offer["revision"] == first["revision"] == second["revision"]


async def test_expired_quote_is_refreshed_with_a_new_deadline_and_revision(
    client: httpx.AsyncClient,
) -> None:
    offer = await find_offer(
        client, "andes-scl-atacama-am", category="transport", origin="Santiago"
    )
    await advance_clock(client, 16)
    refreshed = (await client.get(f"/v1/offers/{offer['id']}")).json()
    assert refreshed["id"] == offer["id"]
    assert refreshed["validUntil"] > offer["validUntil"]
    assert refreshed["revision"] != offer["revision"]
    assert refreshed["price"] == offer["price"]


async def test_flaky_offer_changes_price_on_the_second_retrieval_only(
    client: httpx.AsyncClient,
) -> None:
    offer = await find_offer(client, "altiplano-atacama-adobe")
    first = (await client.get(f"/v1/offers/{offer['id']}")).json()
    second = (await client.get(f"/v1/offers/{offer['id']}")).json()
    third = (await client.get(f"/v1/offers/{offer['id']}")).json()
    assert first["price"] == offer["price"] and first["revision"] == offer["revision"]
    assert Decimal(second["price"]["amount"]) == (
        Decimal(offer["price"]["amount"]) * Decimal("1.08")
    ).quantize(Decimal("0.01"))
    assert second["revision"] != first["revision"]
    assert third["price"] == second["price"] and third["revision"] == second["revision"]


async def test_sells_out_offer_becomes_unavailable(client: httpx.AsyncClient) -> None:
    offer = await find_offer(
        client, "patagonia-torres-base", category="activity", destination="Puerto Natales"
    )
    first = (await client.get(f"/v1/offers/{offer['id']}")).json()
    second = (await client.get(f"/v1/offers/{offer['id']}")).json()
    assert first["available"] is True
    assert second["available"] is False and second["revision"] != first["revision"]

    # A later search does not bring it back.
    again = await find_offer(
        client, "patagonia-torres-base", category="activity", destination="Puerto Natales"
    )
    assert again["available"] is False
