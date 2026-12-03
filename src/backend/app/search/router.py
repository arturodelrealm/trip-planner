from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.clock import ClockDep
from app.core.db import SessionDep
from app.core.errors import ErrorResponse
from app.provider.factory import TravelProviderDep
from app.search import queries
from app.search.cache import SearchCacheDep
from app.search.schemas import SearchOut, SearchRequest
from app.trips.constants import TripRole
from app.trips.dependencies import TripAccess, require_trip_role, trip_not_found

router = APIRouter(prefix="/trips", tags=["search"])


@router.post(
    "/{trip_id}/search",
    responses={
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
async def search(
    body: SearchRequest,
    access: Annotated[TripAccess, Depends(require_trip_role(TripRole.VIEWER))],
    session: SessionDep,
    provider: TravelProviderDep,
    cache: SearchCacheDep,
    clock: ClockDep,
) -> SearchOut:
    """Provider failures are reported per destination as `failed` results, not as an
    error status, so the other destinations' offers remain usable."""
    result = await queries.search_trip(
        session,
        trip_id=access.trip_id,
        user_id=access.user.id,
        criteria=queries.SearchCriteria(**body.model_dump()),
        provider=provider,
        cache=cache,
        clock=clock,
    )
    if result is None:
        raise trip_not_found()
    return SearchOut.model_validate(result)
