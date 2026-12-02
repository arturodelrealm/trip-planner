import uuid
from datetime import date

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import VALIDATION_MESSAGE, AppError, ErrorCode
from app.trips.constants import TripEventKind, TripRole
from app.trips.models import Trip, TripDestination, TripEvent, TripMember
from app.trips.schemas import TripCreate


def check_date_range(starts_on: date, ends_on: date) -> None:
    """Shared by every trip write that sets dates."""
    if ends_on < starts_on:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            VALIDATION_MESSAGE,
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            details={
                "fields": [
                    {
                        "field": "body.ends_on",
                        "message": "The end date must be on or after the start date.",
                    }
                ]
            },
        )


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
