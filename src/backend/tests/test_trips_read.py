import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.auth.queries import CurrentUser
from app.core.clock import get_clock
from app.core.errors import AppError, ErrorCode
from app.main import create_app
from app.trips.constants import TripRole
from app.trips.dependencies import require_trip_role
from app.trips.models import Trip, TripMember
from tests.conftest import FrozenClock, auth_headers, trip_payload

pytestmark = pytest.mark.usefixtures("demo_users")


async def _create_trip(client: httpx.AsyncClient, **overrides: Any) -> dict[str, Any]:
    response = await client.post(
        "/trips", json=trip_payload(**overrides), headers=await auth_headers(client, "organizer")
    )
    assert response.status_code == 201, response.text
    trip: dict[str, Any] = response.json()
    return trip


async def _user(db_session: AsyncSession, username: str) -> User:
    return (await db_session.scalars(select(User).where(User.username == username))).one()


async def _add_member(
    db_session: AsyncSession, trip_id: str, username: str, role: TripRole
) -> None:
    user = await _user(db_session, username)
    db_session.add(TripMember(trip_id=uuid.UUID(trip_id), user_id=user.id, role=role))
    await db_session.commit()


async def test_organizer_finds_the_saved_trip_after_signing_in_again(
    client: httpx.AsyncClient,
) -> None:
    first = await auth_headers(client, "organizer")
    created = (await client.post("/trips", json=trip_payload(), headers=first)).json()
    assert (await client.post("/auth/logout", headers=first)).status_code == 204
    assert (await client.get("/trips", headers=first)).status_code == 401

    second = await auth_headers(client, "organizer")
    listed = await client.get("/trips", headers=second)
    detail = await client.get(f"/trips/{created['id']}", headers=second)

    assert listed.status_code == 200
    assert listed.json() == [created]
    assert detail.status_code == 200
    assert detail.json() == created


async def test_a_saved_trip_is_read_back_by_a_new_app_instance(
    app: FastAPI, client: httpx.AsyncClient, clock: FrozenClock
) -> None:
    created = await _create_trip(client, budget_amount="1234567890.12")

    # A separate application with its own engine and connection pool, as after a restart.
    restarted = create_app(app.state.settings)
    restarted.dependency_overrides[get_clock] = lambda: clock
    try:
        transport = httpx.ASGITransport(app=restarted)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as fresh:
            response = await fresh.get(
                f"/trips/{created['id']}", headers=await auth_headers(fresh, "organizer")
            )
        async with restarted.state.sessionmaker() as session:
            stored = await session.get(Trip, uuid.UUID(created["id"]))
    finally:
        await restarted.state.engine.dispose()

    assert response.status_code == 200
    assert response.json() == created
    assert stored is not None
    assert stored.budget_amount == Decimal("1234567890.12")


async def test_nonparticipants_cannot_see_or_find_the_trip(client: httpx.AsyncClient) -> None:
    created = await _create_trip(client)
    outsider = await auth_headers(client, "outsider")

    listed = await client.get("/trips", headers=outsider)
    hidden = await client.get(f"/trips/{created['id']}", headers=outsider)
    unknown = await client.get(f"/trips/{uuid.uuid4()}", headers=outsider)

    assert listed.status_code == 200
    assert listed.json() == []
    assert hidden.status_code == 404
    assert unknown.status_code == 404
    hidden_body, unknown_body = hidden.json(), unknown.json()
    del hidden_body["request_id"], unknown_body["request_id"]
    assert hidden_body == unknown_body
    assert hidden_body["code"] == ErrorCode.NOT_FOUND


@pytest.mark.parametrize("role", [TripRole.VIEWER, TripRole.EDITOR])
async def test_members_read_the_trip_with_their_own_role(
    client: httpx.AsyncClient, db_session: AsyncSession, role: TripRole
) -> None:
    created = await _create_trip(client)
    await _add_member(db_session, created["id"], role.value, role)
    headers = await auth_headers(client, role.value)

    detail = await client.get(f"/trips/{created['id']}", headers=headers)
    listed = await client.get("/trips", headers=headers)

    assert detail.status_code == 200
    assert detail.json() == created | {"role": role}
    assert [trip["role"] for trip in listed.json()] == [role]


async def test_trips_are_listed_by_start_date_then_name(client: httpx.AsyncClient) -> None:
    await _create_trip(client, name="A late", starts_on="2030-07-01", ends_on="2030-07-02")
    await _create_trip(client, name="B early", starts_on="2030-06-01", ends_on="2030-06-02")
    await _create_trip(client, name="A early", starts_on="2030-06-01", ends_on="2030-06-02")

    response = await client.get("/trips", headers=await auth_headers(client, "organizer"))

    assert [trip["name"] for trip in response.json()] == ["A early", "B early", "A late"]


@pytest.mark.parametrize("path", ["/trips", f"/trips/{uuid.uuid4()}"], ids=["list", "detail"])
async def test_reading_trips_requires_a_session(client: httpx.AsyncClient, path: str) -> None:
    response = await client.get(path)

    assert response.status_code == 401
    assert response.json()["code"] == ErrorCode.NOT_AUTHENTICATED


async def test_a_malformed_trip_id_is_a_validation_error(client: httpx.AsyncClient) -> None:
    response = await client.get(
        "/trips/not-a-uuid", headers=await auth_headers(client, "organizer")
    )

    assert response.status_code == 422
    assert response.json()["code"] == ErrorCode.VALIDATION_ERROR


def test_roles_include_the_permissions_of_lower_roles() -> None:
    assert TripRole.ORGANIZER.at_least(TripRole.EDITOR)
    assert TripRole.ORGANIZER.at_least(TripRole.VIEWER)
    assert TripRole.EDITOR.at_least(TripRole.EDITOR)
    assert not TripRole.VIEWER.at_least(TripRole.EDITOR)
    assert not TripRole.EDITOR.at_least(TripRole.ORGANIZER)


async def _current_user(db_session: AsyncSession, username: str) -> CurrentUser:
    user = await _user(db_session, username)
    return CurrentUser(
        id=user.id, username=user.username, display_name=user.display_name, session_id=uuid.uuid4()
    )


@pytest.mark.parametrize(
    ("username", "min_role", "expected"),
    [
        ("viewer", TripRole.VIEWER, TripRole.VIEWER),
        ("viewer", TripRole.EDITOR, ErrorCode.FORBIDDEN),
        ("editor", TripRole.EDITOR, TripRole.EDITOR),
        ("editor", TripRole.ORGANIZER, ErrorCode.FORBIDDEN),
        ("organizer", TripRole.VIEWER, TripRole.ORGANIZER),
        ("organizer", TripRole.EDITOR, TripRole.ORGANIZER),
        ("organizer", TripRole.ORGANIZER, TripRole.ORGANIZER),
        ("outsider", TripRole.VIEWER, ErrorCode.NOT_FOUND),
    ],
)
async def test_require_trip_role_enforces_the_minimum_role(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    username: str,
    min_role: TripRole,
    expected: TripRole | ErrorCode,
) -> None:
    created = await _create_trip(client)
    await _add_member(db_session, created["id"], "editor", TripRole.EDITOR)
    await _add_member(db_session, created["id"], "viewer", TripRole.VIEWER)
    check = require_trip_role(min_role)
    user = await _current_user(db_session, username)

    if isinstance(expected, TripRole):
        access = await check(
            trip_id=uuid.UUID(created["id"]), current_user=user, session=db_session
        )
        assert access.role == expected
    else:
        with pytest.raises(AppError) as raised:
            await check(trip_id=uuid.UUID(created["id"]), current_user=user, session=db_session)
        assert raised.value.code == expected
