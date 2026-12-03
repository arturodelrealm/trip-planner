import uuid

import httpx
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.core.errors import ErrorCode
from app.trips.constants import TripRole
from app.trips.models import Trip, TripMember
from tests.conftest import SharedTrip, auth_headers


@pytest.mark.parametrize("username", ["viewer", "editor", "organizer"])
async def test_every_participant_role_can_list_members(
    client: httpx.AsyncClient, db_session: AsyncSession, shared_trip: SharedTrip, username: str
) -> None:
    trip_id = uuid.UUID(shared_trip.id)
    # Inserted out of username order, so only the sort can put them in order.
    for extra in ("zoe", "abe"):
        user = User(username=extra, display_name=extra.title(), password_hash="unused")
        db_session.add(user)
        await db_session.flush()
        db_session.add(TripMember(trip_id=trip_id, user_id=user.id, role=TripRole.VIEWER))
    # A version other than the initial one proves it is read from the database.
    await db_session.execute(update(Trip).where(Trip.id == trip_id).values(version=3))
    await db_session.commit()

    response = await client.get(
        f"/trips/{shared_trip.id}/members", headers=await auth_headers(client, username)
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["trip_version"] == 3
    assert [(m["username"], m["role"]) for m in body["members"]] == [
        ("organizer", "organizer"),
        ("editor", "editor"),
        ("abe", "viewer"),
        ("viewer", "viewer"),
        ("zoe", "viewer"),
    ]
    assert body["members"][0] == {
        "user_id": shared_trip.user_ids["organizer"],
        "username": "organizer",
        "display_name": "Olivia Organizer",
        "role": "organizer",
    }


async def test_member_entries_expose_only_public_fields(
    client: httpx.AsyncClient, shared_trip: SharedTrip
) -> None:
    response = await client.get(
        f"/trips/{shared_trip.id}/members", headers=await auth_headers(client, "viewer")
    )

    assert response.status_code == 200
    for member in response.json()["members"]:
        assert set(member) == {"user_id", "username", "display_name", "role"}


async def test_nonparticipant_and_unknown_trip_get_identical_404(
    client: httpx.AsyncClient, shared_trip: SharedTrip
) -> None:
    headers = await auth_headers(client, "outsider")

    outsider = await client.get(f"/trips/{shared_trip.id}/members", headers=headers)
    unknown = await client.get(f"/trips/{uuid.uuid4()}/members", headers=headers)

    assert outsider.status_code == unknown.status_code == 404
    assert outsider.json()["code"] == ErrorCode.NOT_FOUND
    assert outsider.json() | {"request_id": ""} == unknown.json() | {"request_id": ""}


async def test_list_members_requires_authentication(
    client: httpx.AsyncClient, shared_trip: SharedTrip
) -> None:
    response = await client.get(f"/trips/{shared_trip.id}/members")

    assert response.status_code == 401
    assert response.json()["code"] == ErrorCode.NOT_AUTHENTICATED
