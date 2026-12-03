import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status

from app.core.clock import ClockDep
from app.core.db import SessionDep
from app.core.errors import ErrorResponse
from app.itinerary import queries, service
from app.itinerary.schemas import ItemCreate, ItemsReorder, ItineraryOut
from app.provider.factory import TravelProviderDep
from app.trips.constants import TripRole
from app.trips.dependencies import TripAccess, require_trip_role

router = APIRouter(prefix="/trips/{trip_id}/items", tags=["itinerary"])

ViewerAccess = Annotated[TripAccess, Depends(require_trip_role(TripRole.VIEWER))]
EditorAccess = Annotated[TripAccess, Depends(require_trip_role(TripRole.EDITOR))]

_WRITE_ERRORS: dict[int | str, dict[str, Any]] = {
    code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422)
}


@router.get("", responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}})
async def get_itinerary(access: ViewerAccess, session: SessionDep, clock: ClockDep) -> ItineraryOut:
    return ItineraryOut.model_validate(
        await queries.get_itinerary(session, access.trip_id, clock.now())
    )


# Every write answers with the itinerary as stored after commit, including the new version.
@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses=_WRITE_ERRORS | {503: {"model": ErrorResponse}},
)
async def add_item(
    body: ItemCreate,
    access: EditorAccess,
    session: SessionDep,
    provider: TravelProviderDep,
    clock: ClockDep,
) -> ItineraryOut:
    await service.add_item(
        session,
        trip_id=access.trip_id,
        actor_id=access.user.id,
        data=body,
        provider=provider,
        clock=clock,
    )
    return ItineraryOut.model_validate(
        await queries.get_itinerary(session, access.trip_id, clock.now())
    )


# Declared before the item route so "order" is never parsed as an item id.
@router.put("/order", responses=_WRITE_ERRORS)
async def reorder_items(
    body: ItemsReorder, access: EditorAccess, session: SessionDep, clock: ClockDep
) -> ItineraryOut:
    await service.reorder_items(
        session, trip_id=access.trip_id, actor_id=access.user.id, data=body, clock=clock
    )
    return ItineraryOut.model_validate(
        await queries.get_itinerary(session, access.trip_id, clock.now())
    )


@router.delete("/{item_id}", responses=_WRITE_ERRORS)
async def remove_item(
    item_id: uuid.UUID,
    expected_version: Annotated[int, Query(ge=1)],
    access: EditorAccess,
    session: SessionDep,
    clock: ClockDep,
) -> ItineraryOut:
    await service.remove_item(
        session,
        trip_id=access.trip_id,
        actor_id=access.user.id,
        item_id=item_id,
        expected_version=expected_version,
        clock=clock,
    )
    return ItineraryOut.model_validate(
        await queries.get_itinerary(session, access.trip_id, clock.now())
    )
