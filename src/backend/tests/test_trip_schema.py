"""The database itself rejects trip data that breaks the domain rules, as a backstop
behind the API validation."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.trips.constants import TripEventKind, TripRole
from app.trips.models import Trip, TripEvent, TripMember
from tests.conftest import FrozenClock

pytestmark = pytest.mark.usefixtures("demo_users")


def _trip(clock: FrozenClock, **overrides: Any) -> Trip:
    values: dict[str, Any] = {
        "name": "Lisbon",
        "starts_on": date(2030, 6, 10),
        "ends_on": date(2030, 6, 13),
        "travelers": 2,
        "budget_amount": Decimal("1000.00"),
        "created_at": clock.now(),
    } | overrides
    return Trip(**values)


async def test_a_valid_trip_is_stored_with_version_one(
    db_session: AsyncSession, clock: FrozenClock
) -> None:
    trip = _trip(clock)
    db_session.add(trip)
    await db_session.commit()

    assert trip.version == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"ends_on": date(2030, 6, 9)},
        {"travelers": 0},
        {"travelers": 21},
        {"budget_amount": Decimal("-0.01")},
    ],
    ids=["ends-before-start", "no-travelers", "too-many-travelers", "negative-budget"],
)
async def test_database_rejects_invalid_trips(
    db_session: AsyncSession, clock: FrozenClock, overrides: dict[str, Any]
) -> None:
    db_session.add(_trip(clock, **overrides))

    with pytest.raises(IntegrityError):
        await db_session.commit()


async def _organizer_id(db_session: AsyncSession) -> uuid.UUID:
    return (await db_session.scalars(select(User.id).where(User.username == "organizer"))).one()


async def test_database_rejects_a_second_membership_for_the_same_user(
    db_session: AsyncSession, clock: FrozenClock
) -> None:
    trip = _trip(clock)
    db_session.add(trip)
    await db_session.flush()
    user_id = await _organizer_id(db_session)
    db_session.add(TripMember(trip_id=trip.id, user_id=user_id, role=TripRole.ORGANIZER))
    await db_session.flush()
    db_session.add(TripMember(trip_id=trip.id, user_id=user_id, role=TripRole.VIEWER))

    with pytest.raises(IntegrityError):
        await db_session.commit()


async def test_database_rejects_an_unknown_role(
    db_session: AsyncSession, clock: FrozenClock
) -> None:
    trip = _trip(clock)
    db_session.add(trip)
    await db_session.flush()
    user_id = await _organizer_id(db_session)

    with pytest.raises(IntegrityError):
        await db_session.execute(
            text(
                "INSERT INTO trip_members (id, trip_id, user_id, role) "
                "VALUES (:id, :trip_id, :user_id, 'admin')"
            ),
            {"id": uuid.uuid4(), "trip_id": trip.id, "user_id": user_id},
        )


async def test_database_accepts_every_event_kind_and_rejects_others(
    db_session: AsyncSession, clock: FrozenClock
) -> None:
    trip = _trip(clock)
    db_session.add(trip)
    await db_session.flush()
    actor_id = await _organizer_id(db_session)
    db_session.add_all(
        TripEvent(
            trip_id=trip.id,
            trip_version=1,
            kind=kind,
            actor_id=actor_id,
            payload={},
            created_at=clock.now(),
        )
        for kind in TripEventKind
    )
    await db_session.commit()

    with pytest.raises(IntegrityError):
        await db_session.execute(
            text(
                "INSERT INTO trip_events (trip_id, trip_version, kind, actor_id, payload, "
                "created_at) VALUES (:trip_id, 1, 'trip_deleted', :actor_id, '{}', now())"
            ),
            {"trip_id": trip.id, "actor_id": actor_id},
        )
