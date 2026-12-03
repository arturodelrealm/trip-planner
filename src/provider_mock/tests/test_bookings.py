import asyncio
import json

import httpx
from fastapi import FastAPI

from tests.conftest import (
    OTHER_TOKEN,
    advance_clock,
    book,
    booking_body,
    client_for,
    find_offer,
    make_settings,
    start_app,
)

FLIGHT = {"category": "transport", "origin": "Santiago"}


async def flight(client: httpx.AsyncClient) -> dict[str, object]:
    return await find_offer(client, "andes-scl-atacama-am", **FLIGHT)


async def test_accepted_booking_keeps_the_offer_snapshot(client: httpx.AsyncClient) -> None:
    offer = await flight(client)
    response = await book(client, booking_body(offer))
    assert response.status_code == 201
    booking = response.json()
    assert booking["status"] == "confirmed"
    assert booking["offer"] == offer
    assert "failure" not in booking
    assert booking["createdAt"] == booking["updatedAt"]


async def test_retry_with_the_same_key_and_body_returns_the_same_booking(
    client: httpx.AsyncClient,
) -> None:
    body = booking_body(await flight(client))
    first = await book(client, body)
    # Reordered properties are the same semantic request.
    reordered = json.dumps(dict(reversed(list(body.items()))))
    retry = await client.post(
        "/v1/bookings",
        content=reordered,
        headers={"Idempotency-Key": "key-1", "Content-Type": "application/json"},
    )
    assert first.status_code == 201 and retry.status_code == 200
    assert retry.json() == first.json()


async def test_same_key_with_a_different_body_is_an_idempotency_conflict(
    client: httpx.AsyncClient,
) -> None:
    body = booking_body(await flight(client))
    await book(client, body)
    response = await book(client, {**body, "clientReference": "another-reference"})
    assert response.status_code == 409
    assert response.json()["code"] == "IDEMPOTENCY_CONFLICT"


async def test_new_key_for_a_used_reference_is_a_reference_conflict(
    client: httpx.AsyncClient,
) -> None:
    body = booking_body(await flight(client))
    await book(client, body, key="key-1")
    response = await book(client, body, key="key-2")
    assert response.status_code == 409
    assert response.json()["code"] == "REFERENCE_CONFLICT"


async def test_concurrent_identical_requests_create_exactly_one_booking(app: FastAPI) -> None:
    async with client_for(app) as setup:
        body = booking_body(await flight(setup))

    async def attempt() -> httpx.Response:
        async with client_for(app) as c:
            return await book(c, body, key="race-key")

    responses = await asyncio.gather(*(attempt() for _ in range(8)))
    assert sorted(r.status_code for r in responses) == [200] * 7 + [201]
    assert len({r.json()["id"] for r in responses}) == 1


async def test_stale_revision_or_price_is_rejected_without_a_booking(
    client: httpx.AsyncClient,
) -> None:
    offer = await flight(client)
    stale = {**booking_body(offer, "ref-a"), "expectedOfferRevision": "stale"}
    wrong_price = {
        **booking_body(offer, "ref-b"),
        "expectedPrice": {"amount": "1.00", "currency": "USD"},
    }
    for key, body in (("k-a", stale), ("k-b", wrong_price)):
        response = await book(client, body, key=key)
        assert response.status_code == 409
        assert response.json()["code"] == "OFFER_CHANGED"
        lookup = await client.get(f"/v1/bookings/by-reference/{body['clientReference']}")
        assert lookup.status_code == 404


async def test_expired_quote_is_rejected_then_the_refreshed_one_can_be_booked(
    client: httpx.AsyncClient,
) -> None:
    offer = await flight(client)
    await advance_clock(client, 15)
    expired = await book(client, booking_body(offer), key="k-1")
    assert expired.status_code == 409 and expired.json()["code"] == "OFFER_CHANGED"

    refreshed = (await client.get(f"/v1/offers/{offer['id']}")).json()
    accepted = await book(client, booking_body(refreshed), key="k-2")
    assert accepted.status_code == 201


async def test_price_change_requires_accepting_the_new_terms(client: httpx.AsyncClient) -> None:
    offer = await find_offer(client, "altiplano-atacama-adobe")
    await client.get(f"/v1/offers/{offer['id']}")
    changed = (await client.get(f"/v1/offers/{offer['id']}")).json()
    assert (await book(client, booking_body(offer), key="k-1")).json()["code"] == "OFFER_CHANGED"
    accepted = await book(client, booking_body(changed, "ref-2"), key="k-2")
    assert accepted.status_code == 201
    assert accepted.json()["offer"]["price"] == changed["price"]


async def test_unavailable_offer_is_rejected(client: httpx.AsyncClient) -> None:
    offer = await flight(client)
    await client.post(f"/_control/offers/{offer['id']}", json={"available": False})
    response = await book(client, booking_body(offer))
    assert response.status_code == 409
    assert response.json()["code"] == "OFFER_UNAVAILABLE"


async def test_retry_after_the_quote_expired_still_returns_the_booking(
    client: httpx.AsyncClient,
) -> None:
    body = booking_body(await flight(client))
    first = await book(client, body)
    await advance_clock(client, 60)
    retry = await book(client, body)
    assert retry.status_code == 200
    assert retry.json()["id"] == first.json()["id"]


async def test_pending_booking_resolves_after_its_delay_and_never_reverses(
    client: httpx.AsyncClient,
) -> None:
    offer = await find_offer(client, "cordillera-valpo-cerro", destination="Valparaíso")
    created = (await book(client, booking_body(offer))).json()
    assert created["status"] == "pending" and "failure" not in created

    still_pending = (await client.get(f"/v1/bookings/{created['id']}")).json()
    assert still_pending["status"] == "pending"

    await advance_clock(client, 2)  # fixture delay is 90 seconds
    resolved = (await client.get(f"/v1/bookings/{created['id']}")).json()
    assert resolved["status"] == "failed"
    assert resolved["failure"]["code"]
    assert resolved["updatedAt"] > resolved["createdAt"]

    await advance_clock(client, 60)
    later = (await client.get(f"/v1/bookings/by-reference/{created['clientReference']}")).json()
    assert later == resolved
    assert later["offer"] == created["offer"]


async def test_supplier_declined_booking_is_failed_and_replays_as_failed(
    client: httpx.AsyncClient,
) -> None:
    offer = await find_offer(
        client, "desierto-stargazing", category="activity", endsOn="2031-01-13"
    )
    body = booking_body(offer)
    created = await book(client, body)
    assert created.status_code == 201
    assert created.json()["status"] == "failed"
    replay = await book(client, body)
    assert replay.status_code == 200 and replay.json() == created.json()


async def test_bookings_are_visible_only_to_the_caller_that_created_them(app: FastAPI) -> None:
    async with client_for(app) as owner, client_for(app, OTHER_TOKEN) as other:
        body = booking_body(await flight(owner))
        booking = (await book(owner, body)).json()
        assert (await other.get(f"/v1/bookings/{booking['id']}")).status_code == 404
        lookup = await other.get(f"/v1/bookings/by-reference/{body['clientReference']}")
        assert lookup.status_code == 404
        # References and keys are scoped per caller, so the other caller may reuse them.
        assert (await book(other, body)).status_code == 201


async def test_bookings_and_keys_survive_a_provider_restart(
    app: FastAPI, database_url: str
) -> None:
    async with client_for(app) as before:
        body = booking_body(await flight(before))
        booking = (await book(before, body)).json()

    restarted = await start_app(make_settings(database_url))
    try:
        async with client_for(restarted) as after:
            assert (await after.get(f"/v1/bookings/{booking['id']}")).json() == booking
            assert (await book(after, body)).status_code == 200
    finally:
        await restarted.state.engine.dispose()


async def test_missing_idempotency_key_is_400_and_creates_nothing(
    client: httpx.AsyncClient,
) -> None:
    body = booking_body(await flight(client))
    response = await client.post("/v1/bookings", json=body)
    assert response.status_code == 400
    assert (
        await client.get(f"/v1/bookings/by-reference/{body['clientReference']}")
    ).status_code == 404
