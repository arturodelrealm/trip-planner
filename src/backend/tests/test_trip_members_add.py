import asyncio
import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ErrorCode
from app.trips import service
from app.trips.constants import TripEventKind, TripRole
from app.trips.models import Trip, TripEvent
from app.trips.schemas import MemberCreate
from tests.conftest import FrozenClock, SharedTrip, auth_headers, trip_state, wait_until_blocked


def _member(username: str, role: str, version: int = 1) -> dict[str, Any]:
    return {"username": username, "role": role, "expected_version": version}


async def _add(
    client: httpx.AsyncClient, trip_id: str, body: dict[str, Any], as_user: str = "organizer"
) -> httpx.Response:
    return await client.post(
        f"/trips/{trip_id}/members", json=body, headers=await auth_headers(client, as_user)
    )


@pytest.mark.parametrize("role", [TripRole.VIEWER, TripRole.EDITOR])
async def test_organizer_grants_view_or_edit_access(
    client: httpx.AsyncClient, shared_trip: SharedTrip, role: TripRole
) -> None:
    response = await _add(client, shared_trip.id, _member("outsider", role))

    assert response.status_code == 201, response.text
    assert response.json()["trip_version"] == 2
    added = [m for m in response.json()["members"] if m["username"] == "outsider"]
    assert added == [
        {
            "user_id": shared_trip.user_ids["outsider"],
            "username": "outsider",
            "display_name": "Oscar Outsider",
            "role": role,
        }
    ]
    trip = await client.get(
        f"/trips/{shared_trip.id}", headers=await auth_headers(client, "outsider")
    )
    assert trip.status_code == 200
    assert trip.json()["role"] == role


async def test_username_is_normalized_like_login(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    response = await _add(client, shared_trip.id, _member("  OutSider ", TripRole.VIEWER))

    assert response.status_code == 201, response.text
    assert (await trip_state(db_session, shared_trip.id)).roles["outsider"] == TripRole.VIEWER


async def test_successful_add_writes_one_event_and_one_version_bump(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    before = await trip_state(db_session, shared_trip.id)

    response = await _add(client, shared_trip.id, _member("outsider", TripRole.EDITOR))

    assert response.status_code == 201, response.text
    after = await trip_state(db_session, shared_trip.id)
    assert after.version == before.version + 1
    assert after.events == [
        *before.events,
        (
            TripEventKind.MEMBER_ADDED,
            after.version,
            {
                "user_id": shared_trip.user_ids["outsider"],
                "username": "outsider",
                "role": "editor",
            },
        ),
    ]


async def test_member_event_records_the_organizer_as_actor(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    await _add(client, shared_trip.id, _member("outsider", TripRole.VIEWER))

    actor = await db_session.scalar(
        select(TripEvent.actor_id).where(TripEvent.kind == TripEventKind.MEMBER_ADDED)
    )
    assert str(actor) == shared_trip.user_ids["organizer"]


async def test_unknown_username_is_a_field_error(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    before = await trip_state(db_session, shared_trip.id)

    response = await _add(client, shared_trip.id, _member("nobody", TripRole.VIEWER))

    assert response.status_code == 422
    assert response.json()["code"] == ErrorCode.VALIDATION_ERROR
    assert [f["field"] for f in response.json()["details"]["fields"]] == ["body.username"]
    assert await trip_state(db_session, shared_trip.id) == before


@pytest.mark.parametrize(
    "body",
    [
        _member("outsider", "organizer"),
        _member("outsider", "admin"),
        {"username": "outsider", "role": "viewer"},
        _member("outsider", "viewer") | {"user_id": str(uuid.uuid4())},
    ],
    ids=["organizer-role", "unknown-role", "missing-version", "extra-field"],
)
async def test_granting_organizer_or_an_invalid_body_is_rejected(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    body: dict[str, Any],
) -> None:
    before = await trip_state(db_session, shared_trip.id)

    response = await _add(client, shared_trip.id, body)

    assert response.status_code == 422
    assert response.json()["code"] == ErrorCode.VALIDATION_ERROR
    assert await trip_state(db_session, shared_trip.id) == before


@pytest.mark.parametrize("as_user", ["viewer", "editor"])
async def test_viewer_and_editor_cannot_add_members(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip, as_user: str
) -> None:
    before = await trip_state(db_session, shared_trip.id)

    response = await _add(
        client, shared_trip.id, _member("outsider", TripRole.VIEWER), as_user=as_user
    )

    assert response.status_code == 403
    assert response.json()["code"] == ErrorCode.FORBIDDEN
    assert await trip_state(db_session, shared_trip.id) == before


@pytest.mark.parametrize(
    "body", [_member("outsider", TripRole.VIEWER), {"bogus": True}], ids=["valid", "invalid"]
)
async def test_nonparticipant_add_gets_trip_404(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    shared_trip: SharedTrip,
    body: dict[str, Any],
) -> None:
    before = await trip_state(db_session, shared_trip.id)
    unknown_trip = await client.get(
        f"/trips/{uuid.uuid4()}", headers=await auth_headers(client, "outsider")
    )

    for trip_id in (shared_trip.id, str(uuid.uuid4())):
        response = await _add(client, trip_id, body, as_user="outsider")
        assert response.status_code == 404
        assert response.json() | {"request_id": ""} == unknown_trip.json() | {"request_id": ""}
    assert await trip_state(db_session, shared_trip.id) == before


@pytest.mark.parametrize("username", ["editor", "organizer"], ids=["existing-member", "self"])
async def test_existing_member_and_self_add_are_already_member(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip, username: str
) -> None:
    before = await trip_state(db_session, shared_trip.id)

    response = await _add(client, shared_trip.id, _member(username, TripRole.VIEWER))

    assert response.status_code == 409
    assert response.json()["code"] == ErrorCode.ALREADY_MEMBER
    assert await trip_state(db_session, shared_trip.id) == before


async def test_concurrent_duplicate_add_yields_one_member(
    app: FastAPI, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        headers = await auth_headers(client, "organizer")

        async def add_outsider() -> httpx.Response:
            return await client.post(
                f"/trips/{shared_trip.id}/members",
                json=_member("outsider", TripRole.VIEWER),
                headers=headers,
            )

        # Holding the trip row stops the first writer at its version bump with its
        # membership already inserted, so the second must wait on the unique index.
        # The lock mode still lets the inserts check their foreign key to the trip.
        async with app.state.sessionmaker() as holder:
            await holder.execute(
                select(Trip.id)
                .where(Trip.id == uuid.UUID(shared_trip.id))
                .with_for_update(key_share=True)
            )
            requests = asyncio.gather(add_outsider(), add_outsider())
            await wait_until_blocked(db_session, 2)
            await holder.rollback()
        responses = await requests

    assert sorted(r.status_code for r in responses) == [201, 409], [r.text for r in responses]
    conflict = next(r for r in responses if r.status_code == 409)
    assert conflict.json()["code"] == ErrorCode.ALREADY_MEMBER
    state = await trip_state(db_session, shared_trip.id)
    assert state.version == 2
    assert state.roles["outsider"] == TripRole.VIEWER
    assert [kind for kind, _, _ in state.events].count(TripEventKind.MEMBER_ADDED) == 1


async def test_stale_version_is_rejected_without_writes(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip
) -> None:
    # Others saved changes since this client loaded version 1.
    await db_session.execute(
        update(Trip).where(Trip.id == uuid.UUID(shared_trip.id)).values(version=4)
    )
    await db_session.commit()
    before = await trip_state(db_session, shared_trip.id)

    response = await _add(client, shared_trip.id, _member("outsider", TripRole.EDITOR, 1))

    assert response.status_code == 409
    assert response.json()["code"] == ErrorCode.VERSION_CONFLICT
    assert response.json()["details"] == {"current_version": before.version}
    assert await trip_state(db_session, shared_trip.id) == before


async def test_integrity_errors_other_than_a_duplicate_still_surface(
    db_session: AsyncSession, shared_trip: SharedTrip, clock: FrozenClock
) -> None:
    # A missing trip violates the foreign key; it must not be reported as a duplicate.
    with pytest.raises(IntegrityError):
        await service.add_member(
            db_session,
            trip_id=uuid.uuid4(),
            actor_id=uuid.UUID(shared_trip.user_ids["organizer"]),
            data=MemberCreate(username="outsider", role=TripRole.VIEWER, expected_version=1),
            clock=clock,
        )
