import dataclasses
import uuid
from typing import Any

from fastapi import status
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.auth.security import normalize_username
from app.core.clock import Clock
from app.core.db import constraint_name
from app.core.errors import AppError, ErrorCode, check_date_range, field_error
from app.trips import queries
from app.trips.constants import TripEventKind, TripRole
from app.trips.models import Trip, TripDestination, TripEvent, TripMember
from app.trips.schemas import MemberCreate, MemberUpdate, TripCreate, TripUpdate

_UNIQUE_MEMBERSHIP = "uq_trip_members_trip_id_user_id"


async def record_trip_change(
    session: AsyncSession,
    *,
    trip_id: uuid.UUID,
    expected_version: int,
    kind: TripEventKind,
    actor_id: uuid.UUID,
    payload: dict[str, Any],
    clock: Clock,
) -> int:
    """Bumps the trip version if it still equals `expected_version` and records the event
    at the new version. Every trip write calls this inside its own transaction and commits
    afterwards; a conflict raises before anything is committed.

    Call it before changing rows a concurrent writer may also change: the version update
    locks the trip row, so writers queue there and the loser gets a conflict instead of
    tripping over a row the winner already changed."""
    new_version = await session.scalar(
        update(Trip)
        .where(Trip.id == trip_id, Trip.version == expected_version)
        .values(version=Trip.version + 1)
        .returning(Trip.version)
        .execution_options(synchronize_session=False)
    )
    if new_version is None:
        # The update waited for any concurrent writer to commit, so these reads see its change.
        current = await session.scalar(select(Trip.version).where(Trip.id == trip_id))
        since = await queries.events_since(session, trip_id, expected_version)
        raise AppError(
            ErrorCode.VERSION_CONFLICT,
            "The trip was changed by someone else since you loaded it.",
            status.HTTP_409_CONFLICT,
            details={
                "current_version": current,
                "events": [dataclasses.asdict(event) for event in since.events],
                "events_truncated": since.truncated,
            },
        )
    _add_event(session, trip_id, new_version, kind, actor_id, payload, clock)
    return new_version


async def record_trip_event(
    session: AsyncSession,
    *,
    trip_id: uuid.UUID,
    kind: TripEventKind,
    actor_id: uuid.UUID | None,
    payload: dict[str, Any],
    clock: Clock,
) -> None:
    """Records an event at the trip's current version, without a version check or bump,
    for changes outside the trip's version guard (bookings). `actor_id` is None when the
    worker records it. The caller commits."""
    version = (await session.execute(select(Trip.version).where(Trip.id == trip_id))).scalar_one()
    _add_event(session, trip_id, version, kind, actor_id, payload, clock)


def _add_event(
    session: AsyncSession,
    trip_id: uuid.UUID,
    trip_version: int,
    kind: TripEventKind,
    actor_id: uuid.UUID | None,
    payload: dict[str, Any],
    clock: Clock,
) -> None:
    session.add(
        TripEvent(
            trip_id=trip_id,
            trip_version=trip_version,
            kind=kind,
            actor_id=actor_id,
            payload=payload,
            created_at=clock.now(),
        )
    )


async def add_member(
    session: AsyncSession,
    *,
    trip_id: uuid.UUID,
    actor_id: uuid.UUID,
    data: MemberCreate,
    clock: Clock,
) -> None:
    username = normalize_username(data.username)
    user_id = await session.scalar(select(User.id).where(User.username == username))
    if user_id is None:
        raise field_error("body.username", "No user has this username.")
    # The membership is flushed before the version bump: a concurrent add of the same user
    # then waits on the unique index and is reported as a duplicate, not as a conflict.
    session.add(TripMember(trip_id=trip_id, user_id=user_id, role=data.role))
    try:
        await session.flush()
    except IntegrityError as exc:
        if constraint_name(exc) != _UNIQUE_MEMBERSHIP:
            raise
        raise AppError(
            ErrorCode.ALREADY_MEMBER,
            f"{username} is already a member of this trip.",
            status.HTTP_409_CONFLICT,
        ) from exc
    await record_trip_change(
        session,
        trip_id=trip_id,
        expected_version=data.expected_version,
        kind=TripEventKind.MEMBER_ADDED,
        actor_id=actor_id,
        payload={"user_id": str(user_id), "username": username, "role": data.role},
        clock=clock,
    )
    await session.commit()


async def change_member_role(
    session: AsyncSession,
    *,
    trip_id: uuid.UUID,
    actor_id: uuid.UUID,
    user_id: uuid.UUID,
    data: MemberUpdate,
    clock: Clock,
) -> None:
    member, username = await _changeable_member(session, trip_id, user_id)
    previous_role = member.role
    await record_trip_change(
        session,
        trip_id=trip_id,
        expected_version=data.expected_version,
        kind=TripEventKind.MEMBER_ROLE_CHANGED,
        actor_id=actor_id,
        payload={
            "user_id": str(user_id),
            "username": username,
            "role": data.role,
            "previous_role": previous_role,
        },
        clock=clock,
    )
    member.role = data.role
    await session.commit()


async def remove_member(
    session: AsyncSession,
    *,
    trip_id: uuid.UUID,
    actor_id: uuid.UUID,
    user_id: uuid.UUID,
    expected_version: int,
    clock: Clock,
) -> None:
    """Deletes the membership; the event log keeps the history. Access ends with the
    commit, because every request reads the caller's role from the database."""
    member, username = await _changeable_member(session, trip_id, user_id)
    await record_trip_change(
        session,
        trip_id=trip_id,
        expected_version=expected_version,
        kind=TripEventKind.MEMBER_REMOVED,
        actor_id=actor_id,
        payload={"user_id": str(user_id), "username": username, "role": member.role},
        clock=clock,
    )
    await session.delete(member)
    await session.commit()


async def _changeable_member(
    session: AsyncSession, trip_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[TripMember, str]:
    row = (
        await session.execute(
            select(TripMember, User.username)
            .join(User, User.id == TripMember.user_id)
            .where(TripMember.trip_id == trip_id, TripMember.user_id == user_id)
        )
    ).one_or_none()
    if row is None:
        raise AppError(
            ErrorCode.MEMBER_NOT_FOUND,
            "This user is not a member of the trip.",
            status.HTTP_404_NOT_FOUND,
        )
    member, username = row
    # No request may change or remove the organizer, so a trip never loses its organizer.
    if member.role == TripRole.ORGANIZER:
        raise AppError(
            ErrorCode.ORGANIZER_MEMBERSHIP_LOCKED,
            "The trip organizer's membership cannot be changed or removed.",
            status.HTTP_409_CONFLICT,
        )
    return member, username


async def create_trip(
    session: AsyncSession, *, creator_id: uuid.UUID, data: TripCreate, clock: Clock
) -> uuid.UUID:
    """Creates the trip with its creator as organizer, at version 1, in one transaction."""
    check_date_range(data.starts_on, data.ends_on)
    now = clock.now()
    trip = Trip(
        id=uuid.uuid4(),
        name=data.name,
        starts_on=data.starts_on,
        ends_on=data.ends_on,
        travelers=data.travelers,
        budget_amount=data.budget_amount,
        version=1,
        created_at=now,
    )
    session.add(trip)
    # Rows below reference the trip, and without ORM relationships nothing orders the
    # inserts, so the trip is written first.
    await session.flush()
    session.add_all(
        TripDestination(trip_id=trip.id, position=position, name=name)
        for position, name in enumerate(data.destinations)
    )
    session.add(TripMember(trip_id=trip.id, user_id=creator_id, role=TripRole.ORGANIZER))
    session.add(
        TripEvent(
            trip_id=trip.id,
            trip_version=trip.version,
            kind=TripEventKind.TRIP_CREATED,
            actor_id=creator_id,
            payload={"name": trip.name},
            created_at=now,
        )
    )
    await session.commit()
    return trip.id


async def update_trip(
    session: AsyncSession,
    *,
    trip_id: uuid.UUID,
    actor_id: uuid.UUID,
    data: TripUpdate,
    clock: Clock,
) -> None:
    """Replaces the trip's details. The event records each changed field's old and new
    value, so a participant whose edit conflicts can see what someone else changed."""
    check_date_range(data.starts_on, data.ends_on)
    # Lock first so the values compared below are the ones this change replaces.
    trip = (
        await session.execute(
            select(Trip)
            .where(Trip.id == trip_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    destinations = list(
        (
            await session.scalars(
                select(TripDestination.name)
                .where(TripDestination.trip_id == trip_id)
                .order_by(TripDestination.position)
            )
        ).all()
    )
    before = {
        "name": trip.name,
        "destinations": destinations,
        "starts_on": trip.starts_on.isoformat(),
        "ends_on": trip.ends_on.isoformat(),
        "travelers": trip.travelers,
        "budget_amount": str(trip.budget_amount),
    }
    after = {
        "name": data.name,
        "destinations": data.destinations,
        "starts_on": data.starts_on.isoformat(),
        "ends_on": data.ends_on.isoformat(),
        "travelers": data.travelers,
        "budget_amount": str(data.budget_amount),
    }
    changes = {
        field: {"from": before[field], "to": after[field]}
        for field in before
        if before[field] != after[field]
    }
    await record_trip_change(
        session,
        trip_id=trip_id,
        expected_version=data.expected_version,
        kind=TripEventKind.TRIP_UPDATED,
        actor_id=actor_id,
        payload={"changes": changes},
        clock=clock,
    )
    trip.name = data.name
    trip.starts_on = data.starts_on
    trip.ends_on = data.ends_on
    trip.travelers = data.travelers
    trip.budget_amount = data.budget_amount
    if "destinations" in changes:
        await session.execute(delete(TripDestination).where(TripDestination.trip_id == trip_id))
        session.add_all(
            TripDestination(trip_id=trip_id, position=position, name=name)
            for position, name in enumerate(data.destinations)
        )
    await session.commit()
