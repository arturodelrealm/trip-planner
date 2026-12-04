import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response, status

from app.bookings import queries, service
from app.bookings.schemas import BookingCreate, BookingOut, BookingReviewOut
from app.core.clock import ClockDep
from app.core.db import SessionDep
from app.core.errors import ErrorResponse
from app.provider.factory import TravelProviderDep
from app.trips.constants import TripRole
from app.trips.dependencies import TripAccess, require_trip_role

router = APIRouter(prefix="/trips/{trip_id}", tags=["bookings"])

ViewerAccess = Annotated[TripAccess, Depends(require_trip_role(TripRole.VIEWER))]
EditorAccess = Annotated[TripAccess, Depends(require_trip_role(TripRole.EDITOR))]


def _errors(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {code: {"model": ErrorResponse} for code in codes}


@router.post(
    "/items/{item_id}/booking-review",
    responses=_errors(401, 403, 404, 503),
)
async def review_booking(
    item_id: uuid.UUID,
    access: EditorAccess,
    session: SessionDep,
    provider: TravelProviderDep,
    clock: ClockDep,
) -> BookingReviewOut:
    return BookingReviewOut.model_validate(
        await queries.review_booking(
            session, trip_id=access.trip_id, item_id=item_id, provider=provider, clock=clock
        )
    )


@router.post(
    "/bookings",
    status_code=status.HTTP_202_ACCEPTED,
    responses=_errors(401, 403, 404, 409, 422, 503)
    | {200: {"model": BookingOut, "description": "The booking this intent already created."}},
)
async def request_booking(
    body: BookingCreate,
    response: Response,
    access: EditorAccess,
    session: SessionDep,
    provider: TravelProviderDep,
    clock: ClockDep,
) -> BookingOut:
    """Accepted, not booked: the provider's outcome arrives later through the booking's
    status."""
    booking, created = await service.request_booking(
        session,
        trip_id=access.trip_id,
        actor_id=access.user.id,
        data=body,
        provider=provider,
        clock=clock,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return BookingOut.model_validate(booking)


@router.get("/bookings", responses=_errors(401, 404))
async def list_bookings(access: ViewerAccess, session: SessionDep) -> list[BookingOut]:
    """Every booking attempt of the trip, newest first, with the terms accepted for it."""
    return [
        BookingOut.model_validate(booking)
        for booking in await queries.list_trip_bookings(session, access.trip_id)
    ]


@router.get("/bookings/{booking_id}", responses=_errors(401, 404))
async def get_booking(
    booking_id: uuid.UUID, access: ViewerAccess, session: SessionDep
) -> BookingOut:
    return BookingOut.model_validate(
        await queries.get_trip_booking(session, access.trip_id, booking_id)
    )


@router.post(
    "/bookings/{booking_id}/check",
    status_code=status.HTTP_202_ACCEPTED,
    responses=_errors(401, 403, 404, 409),
)
async def check_booking_again(
    booking_id: uuid.UUID, access: EditorAccess, session: SessionDep, clock: ClockDep
) -> BookingOut:
    """Accepted: the booking's status shows the outcome once the check has run."""
    return BookingOut.model_validate(
        await service.check_booking_again(
            session,
            trip_id=access.trip_id,
            booking_id=booking_id,
            actor_id=access.user.id,
            clock=clock,
        )
    )
