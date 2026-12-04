"""Editing trip details, and what a participant learns when their edit loses a race."""

import asyncio
import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ErrorCode
from app.trips import queries
from app.trips.constants import TripEventKind
from tests.conftest import SharedTrip, auth_headers, trip_payload, trip_state


async def _put(
    client: httpx.AsyncClient, shared_trip: SharedTrip, username: str, body: dict[str, Any]
) -> httpx.Response:
    return await client.put(
        f"/trips/{shared_trip.id}", json=body, headers=await auth_headers(client, username)
    )


def _edit(expected_version: int = 1, **overrides: Any) -> dict[str, Any]:
    return trip_payload(**overrides) | {"expected_version": expected_version}


async def test_the_organizer_saves_new_details_and_the_event_lists_each_change(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    response = await _put(
        client,
        shared_trip,
        "organizer",
        _edit(name="Porto weekend", destinations=["Porto"], budget_amount="1800.50"),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["version"] == 2
    assert body["name"] == "Porto weekend"
    assert body["destinations"] == ["Porto"]
    assert body["budget_amount"] == "1800.50"
    state = await trip_state(db_session, shared_trip.id)
    assert state.version == 2
    assert state.events[-1] == (
        TripEventKind.TRIP_UPDATED,
        2,
        {
            "changes": {
                "name": {"from": "Lisbon offsite", "to": "Porto weekend"},
                "destinations": {"from": ["Lisbon", "Porto"], "to": ["Porto"]},
                "budget_amount": {"from": "2500.00", "to": "1800.50"},
            }
        },
    )
    reread = await client.get(
        f"/trips/{shared_trip.id}", headers=await auth_headers(client, "editor")
    )
    assert reread.json()["destinations"] == ["Porto"]


@pytest.mark.parametrize(
    ("username", "status"), [("editor", 403), ("viewer", 403), ("outsider", 404)]
)
async def test_only_the_organizer_can_edit_and_outsiders_cannot_see_the_trip(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    username: str,
    status: int,
) -> None:
    before = await trip_state(db_session, shared_trip.id)

    response = await _put(client, shared_trip, username, _edit(name="Taken over"))

    assert response.status_code == status
    assert await trip_state(db_session, shared_trip.id) == before


async def test_an_outsider_with_a_stale_version_gets_404_not_the_events(
    client: httpx.AsyncClient, shared_trip: SharedTrip
) -> None:
    assert (await _put(client, shared_trip, "organizer", _edit(name="v2"))).status_code == 200

    response = await _put(client, shared_trip, "outsider", _edit(name="Stale"))

    assert response.status_code == 404
    assert "details" not in response.json()


async def test_invalid_dates_save_nothing(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    before = await trip_state(db_session, shared_trip.id)

    response = await _put(
        client, shared_trip, "organizer", _edit(starts_on="2030-06-13", ends_on="2030-06-10")
    )

    assert response.status_code == 422
    assert response.json()["details"]["fields"][0]["field"] == "body.ends_on"
    assert await trip_state(db_session, shared_trip.id) == before


async def test_parallel_edits_with_the_same_version_save_one_and_explain_it_to_the_other(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    headers = await auth_headers(client, "organizer")

    responses = await asyncio.gather(
        *(
            client.put(f"/trips/{shared_trip.id}", json=_edit(name=name), headers=headers)
            for name in ("First name", "Second name")
        )
    )

    assert sorted(response.status_code for response in responses) == [200, 409]
    winner, loser = sorted(responses, key=lambda response: response.status_code)
    details = loser.json()["details"]
    assert loser.json()["code"] == ErrorCode.VERSION_CONFLICT
    assert details["current_version"] == 2
    [event] = details["events"]
    assert event["kind"] == TripEventKind.TRIP_UPDATED
    assert event["trip_version"] == 2
    assert event["actor"] == "Olivia Organizer"
    assert event["payload"]["changes"]["name"]["to"] == winner.json()["name"]
    state = await trip_state(db_session, shared_trip.id)
    assert state.version == 2
    assert [kind for kind, _, _ in state.events].count(TripEventKind.TRIP_UPDATED) == 1


async def test_a_membership_change_makes_a_concurrent_trip_edit_conflict(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    removed = await client.delete(
        f"/trips/{shared_trip.id}/members/{shared_trip.user_ids['viewer']}",
        params={"expected_version": 1},
        headers=await auth_headers(client, "organizer"),
    )
    assert removed.status_code == 200

    response = await _put(client, shared_trip, "organizer", _edit(name="Too late"))

    assert response.status_code == 409
    [event] = response.json()["details"]["events"]
    assert event["kind"] == TripEventKind.MEMBER_REMOVED
    assert event["payload"]["username"] == "viewer"


async def test_events_since_keeps_the_most_recent_and_says_it_left_some_out(
    app: FastAPI, client: httpx.AsyncClient, shared_trip: SharedTrip
) -> None:
    for version in range(1, 5):
        response = await _put(
            client, shared_trip, "organizer", _edit(version, name=f"Name {version}")
        )
        assert response.status_code == 200

    async with app.state.sessionmaker() as session:
        since = await queries.events_since(session, uuid.UUID(shared_trip.id), 1, limit=2)

    assert [event.trip_version for event in since.events] == [4, 5]
    assert since.truncated is True
