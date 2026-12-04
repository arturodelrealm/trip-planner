import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status

from app.auth.dependencies import CurrentUserDep
from app.core.clock import ClockDep
from app.core.db import SessionDep
from app.core.errors import ErrorResponse
from app.trips import queries, service
from app.trips.constants import TripRole
from app.trips.dependencies import TripAccess, require_trip_role, trip_not_found
from app.trips.schemas import (
    MemberCreate,
    MemberUpdate,
    TripCreate,
    TripMembersOut,
    TripOut,
    TripUpdate,
)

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


@router.get("", responses={401: {"model": ErrorResponse}})
async def list_trips(current_user: CurrentUserDep, session: SessionDep) -> list[TripOut]:
    return [
        TripOut.model_validate(view) for view in await queries.list_trips(session, current_user.id)
    ]


@router.get("/{trip_id}", responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}})
async def get_trip(
    access: Annotated[TripAccess, Depends(require_trip_role(TripRole.VIEWER))],
    session: SessionDep,
) -> TripOut:
    view = await queries.get_trip(session, access.trip_id, access.user.id)
    if view is None:
        raise trip_not_found()
    return TripOut.model_validate(view)


@router.put(
    "/{trip_id}",
    responses={code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422)},
)
async def update_trip(
    body: TripUpdate,
    access: Annotated[TripAccess, Depends(require_trip_role(TripRole.ORGANIZER))],
    session: SessionDep,
    clock: ClockDep,
) -> TripOut:
    await service.update_trip(
        session, trip_id=access.trip_id, actor_id=access.user.id, data=body, clock=clock
    )
    view = await queries.get_trip(session, access.trip_id, access.user.id)
    assert view is not None
    return TripOut.model_validate(view)


@router.get(
    "/{trip_id}/members",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def list_members(
    access: Annotated[TripAccess, Depends(require_trip_role(TripRole.VIEWER))],
    session: SessionDep,
) -> TripMembersOut:
    return TripMembersOut.model_validate(await queries.list_members(session, access.trip_id))


_MEMBER_WRITE_ERRORS: dict[int | str, dict[str, Any]] = {
    code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422)
}


@router.post(
    "/{trip_id}/members", status_code=status.HTTP_201_CREATED, responses=_MEMBER_WRITE_ERRORS
)
async def add_member(
    body: MemberCreate,
    access: Annotated[TripAccess, Depends(require_trip_role(TripRole.ORGANIZER))],
    session: SessionDep,
    clock: ClockDep,
) -> TripMembersOut:
    await service.add_member(
        session, trip_id=access.trip_id, actor_id=access.user.id, data=body, clock=clock
    )
    return TripMembersOut.model_validate(await queries.list_members(session, access.trip_id))


@router.patch("/{trip_id}/members/{user_id}", responses=_MEMBER_WRITE_ERRORS)
async def change_member_role(
    user_id: uuid.UUID,
    body: MemberUpdate,
    access: Annotated[TripAccess, Depends(require_trip_role(TripRole.ORGANIZER))],
    session: SessionDep,
    clock: ClockDep,
) -> TripMembersOut:
    await service.change_member_role(
        session,
        trip_id=access.trip_id,
        actor_id=access.user.id,
        user_id=user_id,
        data=body,
        clock=clock,
    )
    return TripMembersOut.model_validate(await queries.list_members(session, access.trip_id))


# Returns the new member list instead of 204: the client needs the new trip version.
@router.delete("/{trip_id}/members/{user_id}", responses=_MEMBER_WRITE_ERRORS)
async def remove_member(
    user_id: uuid.UUID,
    expected_version: Annotated[int, Query(ge=1)],
    access: Annotated[TripAccess, Depends(require_trip_role(TripRole.ORGANIZER))],
    session: SessionDep,
    clock: ClockDep,
) -> TripMembersOut:
    await service.remove_member(
        session,
        trip_id=access.trip_id,
        actor_id=access.user.id,
        user_id=user_id,
        expected_version=expected_version,
        clock=clock,
    )
    return TripMembersOut.model_validate(await queries.list_members(session, access.trip_id))
