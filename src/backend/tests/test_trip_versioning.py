"""Every trip write goes through `record_trip_change`; these tests pin its guarantees."""

import asyncio
import uuid

import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.trips.constants import TripEventKind
from app.trips.service import record_trip_change
from tests.conftest import FrozenClock, SharedTrip, trip_state, wait_until_blocked


async def _change(
    session: AsyncSession, shared_trip: SharedTrip, clock: FrozenClock, expected_version: int
) -> int:
    version = await record_trip_change(
        session,
        trip_id=uuid.UUID(shared_trip.id),
        expected_version=expected_version,
        kind=TripEventKind.MEMBER_ADDED,
        actor_id=uuid.UUID(shared_trip.user_ids["organizer"]),
        payload={"probe": True},
        clock=clock,
    )
    await session.commit()
    return version


async def test_matching_version_bumps_once_and_records_event(
    app: FastAPI, db_session: AsyncSession, shared_trip: SharedTrip, clock: FrozenClock
) -> None:
    before = await trip_state(db_session, shared_trip.id)

    async with app.state.sessionmaker() as session:
        new_version = await _change(session, shared_trip, clock, expected_version=1)

    after = await trip_state(db_session, shared_trip.id)
    assert new_version == after.version == before.version + 1
    assert after.events == [*before.events, (TripEventKind.MEMBER_ADDED, 2, {"probe": True})]


async def test_stale_version_raises_conflict_with_current_version(
    app: FastAPI, db_session: AsyncSession, shared_trip: SharedTrip, clock: FrozenClock
) -> None:
    for expected_version in (1, 2, 3):
        async with app.state.sessionmaker() as session:
            await _change(session, shared_trip, clock, expected_version=expected_version)
    before = await trip_state(db_session, shared_trip.id)

    async with app.state.sessionmaker() as session:
        with pytest.raises(AppError) as raised:
            await _change(session, shared_trip, clock, expected_version=1)

    assert raised.value.code == ErrorCode.VERSION_CONFLICT
    assert raised.value.status_code == 409
    details = raised.value.details
    assert details is not None
    assert details["current_version"] == 4
    assert [event["trip_version"] for event in details["events"]] == [2, 3, 4]
    assert details["events_truncated"] is False
    assert await trip_state(db_session, shared_trip.id) == before


async def test_parallel_changes_with_same_version_one_wins(
    app: FastAPI, db_session: AsyncSession, shared_trip: SharedTrip, clock: FrozenClock
) -> None:
    async def second_writer() -> int | AppError:
        async with app.state.sessionmaker() as session:
            try:
                return await _change(session, shared_trip, clock, expected_version=1)
            except AppError as error:
                return error

    async with app.state.sessionmaker() as first:
        # The first writer's change is in flight but not committed when the second starts.
        await record_trip_change(
            first,
            trip_id=uuid.UUID(shared_trip.id),
            expected_version=1,
            kind=TripEventKind.MEMBER_ADDED,
            actor_id=uuid.UUID(shared_trip.user_ids["organizer"]),
            payload={"probe": True},
            clock=clock,
        )
        second = asyncio.create_task(second_writer())
        await wait_until_blocked(db_session, 1)
        await first.commit()
    result = await second

    assert isinstance(result, AppError)
    assert result.code == ErrorCode.VERSION_CONFLICT
    assert result.details is not None
    assert result.details["current_version"] == 2
    # The loser sees the winner's change, committed while it waited on the trip row.
    assert [(event["kind"], event["trip_version"]) for event in result.details["events"]] == [
        (TripEventKind.MEMBER_ADDED, 2)
    ]
    state = await trip_state(db_session, shared_trip.id)
    assert state.version == 2
    assert [kind for kind, _, _ in state.events].count(TripEventKind.MEMBER_ADDED) == 1
