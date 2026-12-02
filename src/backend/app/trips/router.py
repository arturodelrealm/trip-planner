from fastapi import APIRouter, status

from app.auth.dependencies import CurrentUserDep
from app.core.clock import ClockDep
from app.core.db import SessionDep
from app.core.errors import ErrorResponse
from app.trips import queries, service
from app.trips.schemas import TripCreate, TripOut

router = APIRouter(prefix="/trips", tags=["trips"])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses={401: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
async def create_trip(
    body: TripCreate, current_user: CurrentUserDep, session: SessionDep, clock: ClockDep
) -> TripOut:
    trip_id = await service.create_trip(session, creator_id=current_user.id, data=body, clock=clock)
    # Respond with what the database holds, so the client sees exactly what was saved.
    view = await queries.get_trip(session, trip_id, current_user.id)
    assert view is not None
    return TripOut.model_validate(view)
