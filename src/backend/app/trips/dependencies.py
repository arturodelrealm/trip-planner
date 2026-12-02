import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import status

from app.auth.dependencies import CurrentUserDep
from app.auth.queries import CurrentUser
from app.core.db import SessionDep
from app.core.errors import AppError, ErrorCode
from app.trips import queries
from app.trips.constants import TripRole


@dataclass(frozen=True)
class TripAccess:
    trip_id: uuid.UUID
    user: CurrentUser
    role: TripRole


def trip_not_found() -> AppError:
    """The single 404 for a trip the caller cannot see, whether or not it exists."""
    return AppError(ErrorCode.NOT_FOUND, "Trip not found.", status.HTTP_404_NOT_FOUND)


def require_trip_role(min_role: TripRole) -> Callable[..., Awaitable[TripAccess]]:
    """Authorizes every trip-scoped entry point. Nonparticipants get the same 404 as an
    unknown trip, so trip ids do not reveal which trips exist."""

    async def dependency(
        trip_id: uuid.UUID, current_user: CurrentUserDep, session: SessionDep
    ) -> TripAccess:
        role = await queries.get_member_role(session, trip_id, current_user.id)
        if role is None:
            raise trip_not_found()
        if not role.at_least(min_role):
            raise AppError(
                ErrorCode.FORBIDDEN,
                f"This action requires the {min_role} role or higher.",
                status.HTTP_403_FORBIDDEN,
            )
        return TripAccess(trip_id=trip_id, user=current_user, role=role)

    return dependency
