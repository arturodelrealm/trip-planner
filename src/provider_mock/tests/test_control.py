import asyncio

import httpx
from fastapi import FastAPI

from tests.conftest import book, booking_body, client_for, find_offer, search

FLIGHT = {"category": "transport", "origin": "Santiago"}


async def test_lost_response_commits_the_booking_before_answering(app: FastAPI) -> None:
    async with client_for(app) as c:
        offer = await find_offer(c, "andes-scl-atacama-am", **FLIGHT)
        body = booking_body(offer)
        await c.post("/_control/next-booking", json={"lostResponse": True})

        # The client gives up before the delayed response arrives.
        try:
            await asyncio.wait_for(book(c, body), timeout=0.2)
        except TimeoutError:
            pass
        else:
            raise AssertionError("the response was not delayed")

        reconciled = await c.get(f"/v1/bookings/by-reference/{body['clientReference']}")
        assert reconciled.status_code == 200
        assert reconciled.json()["status"] == "confirmed"
        # Replaying the same key returns the committed booking promptly; the arm is used up.
        replay = await book(c, body)
        assert replay.status_code == 200 and replay.json()["id"] == reconciled.json()["id"]
        state = (await c.get("/_control/state")).json()
        assert state["nextBookingRemaining"] == 0


async def test_armed_outcome_overrides_the_fixture_for_count_bookings(
    client: httpx.AsyncClient,
) -> None:
    offer = await find_offer(client, "andes-scl-atacama-am", **FLIGHT)
    await client.post("/_control/next-booking", json={"outcome": "pending_then_confirmed"})
    first = (await book(client, booking_body(offer, "ref-1"), key="k-1")).json()
    second = (await book(client, booking_body(offer, "ref-2"), key="k-2")).json()
    assert first["status"] == "pending"
    assert second["status"] == "confirmed"


async def test_supplier_override_switches_a_complete_search_to_partial_and_back(
    client: httpx.AsyncClient,
) -> None:
    route = {"category": "transport", "origin": "Santiago", "destination": "Valparaíso"}
    await client.post("/_control/suppliers/ruta-sur-buses", json={"behavior": "normal"})
    assert (await search(client, **route)).json()["partial"] is False

    await client.delete("/_control/suppliers/ruta-sur-buses")
    assert (await search(client, **route)).json()["partial"] is True


async def test_global_failure_modes_affect_every_contract_operation(
    client: httpx.AsyncClient,
) -> None:
    await client.post("/_control/failure", json={"mode": "unavailable"})
    assert (await search(client)).status_code == 503
    assert (await client.get("/v1/bookings/anything")).status_code == 503

    await client.post("/_control/failure", json={"mode": "rate_limited"})
    limited = await search(client)
    assert limited.status_code == 429 and limited.headers["Retry-After"]

    await client.post("/_control/failure", json={"mode": "none"})
    assert (await search(client)).status_code == 200


async def test_reset_forgets_bookings_offers_and_clock(client: httpx.AsyncClient) -> None:
    offer = await find_offer(client, "andes-scl-atacama-am", **FLIGHT)
    booking = (await book(client, booking_body(offer))).json()
    await client.post("/_control/clock", json={"advanceMinutes": 30})

    state = (await client.post("/_control/reset")).json()
    assert state["clockOffsetSeconds"] == 0
    assert (await client.get(f"/v1/bookings/{booking['id']}")).status_code == 404
    assert (await client.get(f"/v1/offers/{offer['id']}")).status_code == 404


async def test_offer_override_changes_the_price_and_revision(client: httpx.AsyncClient) -> None:
    offer = await find_offer(client, "andes-scl-atacama-am", **FLIGHT)
    await client.post(f"/_control/offers/{offer['id']}", json={"price": "199.90"})
    current = (await client.get(f"/v1/offers/{offer['id']}")).json()
    assert current["price"] == {"amount": "199.90", "currency": "USD"}
    assert current["revision"] != offer["revision"]
