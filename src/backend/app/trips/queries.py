import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.trips.constants import TripRole
from app.trips.models import Trip, TripDestination, TripMember


@dataclass(frozen=True)
class TripView:
    """A trip as seen by one member."""

    id: uuid.UUID
    name: str
    destinations: list[str]
    starts_on: date
    ends_on: date
    travelers: int
    budget_amount: Decimal
    version: int
    role: TripRole
    created_at: datetime


@dataclass(frozen=True)
class MemberView:
    user_id: uuid.UUID
    username: str
    display_name: str
    role: TripRole


@dataclass(frozen=True)
class TripMembersView:
    trip_version: int
    members: list[MemberView]


async def list_members(session: AsyncSession, trip_id: uuid.UUID) -> TripMembersView:
    """Members ordered from the highest role down, then by username. Callers authorize
    first; the trip must exist."""
    version = (
        await session.execute(
            select(Trip.version).where(Trip.id == trip_id).execution_options(populate_existing=True)
        )
    ).scalar_one()
    rows = await session.execute(
        select(User.id, User.username, User.display_name, TripMember.role)
        .join(TripMember, TripMember.user_id == User.id)
        .where(TripMember.trip_id == trip_id)
    )
    members = [MemberView(*row) for row in rows]
    members.sort(key=lambda member: (-member.role.rank, member.username))
    return TripMembersView(trip_version=version, members=members)


async def get_member_role(
    session: AsyncSession, trip_id: uuid.UUID, user_id: uuid.UUID
) -> TripRole | None:
    """The user's role on the trip, or None for a nonparticipant or an unknown trip."""
    role: TripRole | None = await session.scalar(
        select(TripMember.role).where(TripMember.trip_id == trip_id, TripMember.user_id == user_id)
    )
    return role


async def list_trips(session: AsyncSession, user_id: uuid.UUID) -> list[TripView]:
    """Trips the user is a member of, ordered by start date, then name."""
    rows = (
        await session.execute(
            select(Trip, TripMember.role)
            .join(TripMember, TripMember.trip_id == Trip.id)
            .where(TripMember.user_id == user_id)
            .order_by(Trip.starts_on, Trip.name, Trip.id)
            .execution_options(populate_existing=True)
        )
    ).all()
    destinations = await _destinations(session, [trip.id for trip, _ in rows])
    return [_view(trip, role, destinations[trip.id]) for trip, role in rows]


async def get_trip(
    session: AsyncSession, trip_id: uuid.UUID, user_id: uuid.UUID
) -> TripView | None:
    """Returns the trip only if `user_id` is a member."""
    row = (
        await session.execute(
            select(Trip, TripMember.role)
            .join(TripMember, TripMember.trip_id == Trip.id)
            .where(Trip.id == trip_id, TripMember.user_id == user_id)
            # Read stored values even if this session still holds the object it wrote.
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if row is None:
        return None
    trip, role = row
    destinations = await _destinations(session, [trip.id])
    return _view(trip, role, destinations[trip.id])


async def _destinations(
    session: AsyncSession, trip_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[str]]:
    rows = await session.execute(
        select(TripDestination.trip_id, TripDestination.name)
        .where(TripDestination.trip_id.in_(trip_ids))
        .order_by(TripDestination.trip_id, TripDestination.position)
    )
    by_trip: dict[uuid.UUID, list[str]] = defaultdict(list)
    for trip_id, name in rows:
        by_trip[trip_id].append(name)
    return by_trip


def _view(trip: Trip, role: TripRole, destinations: list[str]) -> TripView:
    return TripView(
        id=trip.id,
        name=trip.name,
        destinations=destinations,
        starts_on=trip.starts_on,
        ends_on=trip.ends_on,
        travelers=trip.travelers,
        budget_amount=trip.budget_amount,
        version=trip.version,
        role=role,
        created_at=trip.created_at,
    )
