"""Idempotent demo data. Run with `python -m app.seed`.

Demo credentials are documented in the README; they are local test identities,
not secrets.
"""

import asyncio
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.auth.security import hash_password
from app.core.clock import Clock, SystemClock
from app.core.config import Settings
from app.core.db import create_engine, create_sessionmaker
from app.trips import queries as trips_queries
from app.trips import service as trips_service
from app.trips.constants import TripRole
from app.trips.models import TripMember
from app.trips.schemas import TripCreate

DEMO_USERS = (
    ("organizer", "Olivia Organizer", "organizer-demo"),
    ("editor", "Eddie Editor", "editor-demo"),
    ("viewer", "Vera Viewer", "viewer-demo"),
    ("outsider", "Oscar Outsider", "outsider-demo"),
)

# Destinations and dates match the provider mock catalog, so searches from the demo
# trip return offers in every category.
DEMO_TRIP = TripCreate(
    name="Atacama and Valparaíso team trip",
    destinations=["San Pedro de Atacama", "Valparaíso"],
    starts_on=date(2031, 1, 10),
    ends_on=date(2031, 1, 14),
    travelers=3,
    budget_amount=Decimal("3000.00"),
)
# `organizer` creates the trip; `outsider` deliberately has no membership.
DEMO_TRIP_MEMBERS = (("editor", TripRole.EDITOR), ("viewer", TripRole.VIEWER))


async def seed_users(session: AsyncSession) -> int:
    """Creates missing demo users and returns how many were created. Existing users,
    including their passwords, are left untouched."""
    existing = set((await session.scalars(select(User.username))).all())
    created = 0
    for username, display_name, password in DEMO_USERS:
        if username in existing:
            continue
        session.add(
            User(
                username=username, display_name=display_name, password_hash=hash_password(password)
            )
        )
        created += 1
    await session.commit()
    return created


async def seed_demo_trip(session: AsyncSession, clock: Clock) -> bool:
    """Ensures the demo trip and its memberships exist and returns whether anything was
    created. Each piece is checked on its own, so an interrupted run converges."""
    users = {user.username: user.id for user in await session.scalars(select(User))}
    organizer_id = users["organizer"]
    trip_id = next(
        (
            trip.id
            for trip in await trips_queries.list_trips(session, organizer_id)
            if trip.name == DEMO_TRIP.name and trip.role == TripRole.ORGANIZER
        ),
        None,
    )
    created = trip_id is None
    if trip_id is None:
        trip_id = await trips_service.create_trip(
            session, creator_id=organizer_id, data=DEMO_TRIP, clock=clock
        )

    members = set(
        await session.scalars(select(TripMember.user_id).where(TripMember.trip_id == trip_id))
    )
    for username, role in DEMO_TRIP_MEMBERS:
        if users[username] not in members:
            session.add(TripMember(trip_id=trip_id, user_id=users[username], role=role))
            created = True
    await session.commit()
    return created


async def _main() -> None:
    engine = create_engine(Settings().database_url)
    try:
        async with create_sessionmaker(engine)() as session:
            users = await seed_users(session)
            trip = await seed_demo_trip(session, SystemClock())
        print(
            f"Seed complete: {users} demo user(s) created; "
            f"demo trip {'created or repaired' if trip else 'already present'}."
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(_main())
