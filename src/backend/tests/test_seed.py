from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.auth.security import verify_password
from app.seed import DEMO_TRIP, DEMO_USERS, seed_demo_trip, seed_users
from app.trips.constants import TripEventKind, TripRole
from app.trips.models import Trip, TripEvent, TripMember
from app.trips.queries import list_trips
from tests.conftest import FrozenClock


async def test_seed_creates_demo_users_once_and_keeps_existing_ones(
    db_session: AsyncSession,
) -> None:
    assert await seed_users(db_session) == len(DEMO_USERS)
    assert await seed_users(db_session) == 0

    users = (await db_session.scalars(select(User))).all()
    assert sorted(user.username for user in users) == sorted(u for u, _, _ in DEMO_USERS)
    for user in users:
        password = next(p for u, _, p in DEMO_USERS if u == user.username)
        assert user.password_hash != password
        assert verify_password(password, user.password_hash)


async def _memberships(db_session: AsyncSession) -> dict[str, TripRole]:
    rows = await db_session.execute(
        select(User.username, TripMember.role).join(TripMember, TripMember.user_id == User.id)
    )
    return {username: role for username, role in rows}


async def _counts(db_session: AsyncSession) -> tuple[int, int, int]:
    return (
        await db_session.scalar(select(func.count()).select_from(Trip)) or 0,
        await db_session.scalar(select(func.count()).select_from(TripMember)) or 0,
        await db_session.scalar(select(func.count()).select_from(TripEvent)) or 0,
    )


async def test_seed_creates_the_demo_trip_with_one_member_per_role(
    db_session: AsyncSession, clock: FrozenClock
) -> None:
    await seed_users(db_session)

    assert await seed_demo_trip(db_session, clock) is True

    organizer_id = (
        await db_session.scalars(select(User.id).where(User.username == "organizer"))
    ).one()
    [trip] = await list_trips(db_session, organizer_id)
    assert (
        trip.name,
        trip.destinations,
        trip.starts_on,
        trip.ends_on,
        trip.travelers,
        trip.budget_amount,
        trip.version,
        trip.role,
    ) == (
        DEMO_TRIP.name,
        DEMO_TRIP.destinations,
        DEMO_TRIP.starts_on,
        DEMO_TRIP.ends_on,
        DEMO_TRIP.travelers,
        DEMO_TRIP.budget_amount,
        1,
        TripRole.ORGANIZER,
    )
    assert await _memberships(db_session) == {
        "organizer": TripRole.ORGANIZER,
        "editor": TripRole.EDITOR,
        "viewer": TripRole.VIEWER,
    }
    event = (await db_session.scalars(select(TripEvent))).one()
    assert event.kind == TripEventKind.TRIP_CREATED


async def test_seeding_the_demo_trip_again_creates_nothing(
    db_session: AsyncSession, clock: FrozenClock
) -> None:
    await seed_users(db_session)
    await seed_demo_trip(db_session, clock)
    before = await _counts(db_session)

    assert await seed_demo_trip(db_session, clock) is False
    assert await _counts(db_session) == before == (1, 3, 1)


async def test_seed_restores_a_membership_missing_after_an_interrupted_run(
    db_session: AsyncSession, clock: FrozenClock
) -> None:
    await seed_users(db_session)
    await seed_demo_trip(db_session, clock)
    editor_id = (await db_session.scalars(select(User.id).where(User.username == "editor"))).one()
    await db_session.execute(delete(TripMember).where(TripMember.user_id == editor_id))
    await db_session.commit()

    assert await seed_demo_trip(db_session, clock) is True
    assert (await _memberships(db_session))["editor"] == TripRole.EDITOR
    assert await _counts(db_session) == (1, 3, 1)
