"""Trip search. Reads only: results are estimates and are never stored as trip data."""

import asyncio
import uuid
from dataclasses import dataclass
from datetime import date, datetime

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.errors import check_date_range, field_error
from app.provider.interface import (
    Category,
    Offer,
    ProviderError,
    ProviderRateLimited,
    SearchQuery,
    SupplierWarning,
    TravelProvider,
)
from app.search.cache import SearchCache
from app.search.constants import SearchStatus
from app.trips import queries as trip_queries

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class SearchCriteria:
    """What the caller asked for; omitted values default to the trip's."""

    category: Category
    destination: str | None = None
    origin: str | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    travelers: int | None = None


@dataclass(frozen=True)
class ResultGroup:
    """The outcome of one provider search, for one destination."""

    destination: str
    status: SearchStatus
    searched_at: datetime | None
    cached: bool
    offers: tuple[Offer, ...] = ()
    warnings: tuple[SupplierWarning, ...] = ()
    retry_after: int | None = None
    error_message: str | None = None
    provider_request_id: str | None = None


@dataclass(frozen=True)
class TripSearch:
    trip_id: uuid.UUID
    category: Category
    origin: str | None
    starts_on: date
    ends_on: date
    travelers: int
    results: list[ResultGroup]


async def search_trip(
    session: AsyncSession,
    *,
    trip_id: uuid.UUID,
    user_id: uuid.UUID,
    criteria: SearchCriteria,
    provider: TravelProvider,
    cache: SearchCache,
    clock: Clock,
) -> TripSearch | None:
    """Searches one category in each requested destination, concurrently. A provider
    failure becomes a `failed` group, so the other destinations' results stay usable.
    Returns None if the user cannot see the trip."""
    trip = await trip_queries.get_trip(session, trip_id, user_id)
    if trip is None:
        return None
    # Give the connection back to the pool before waiting on the provider.
    await session.rollback()
    starts_on = criteria.starts_on or trip.starts_on
    ends_on = criteria.ends_on or trip.ends_on
    check_date_range(starts_on, ends_on)
    if criteria.category == Category.TRANSPORT and criteria.origin is None:
        raise field_error("body.origin", "Transport searches need an origin.")
    origin = criteria.origin if criteria.category == Category.TRANSPORT else None
    travelers = criteria.travelers or trip.travelers
    destinations = [criteria.destination] if criteria.destination else trip.destinations

    queries = [
        SearchQuery(
            category=criteria.category,
            destination=destination,
            starts_on=starts_on,
            ends_on=ends_on,
            travelers=travelers,
            origin=origin,
        )
        for destination in destinations
    ]
    results = await asyncio.gather(*(_search_one(q, provider, cache, clock) for q in queries))
    return TripSearch(
        trip_id=trip_id,
        category=criteria.category,
        origin=origin,
        starts_on=starts_on,
        ends_on=ends_on,
        travelers=travelers,
        results=list(results),
    )


async def _search_one(
    query: SearchQuery, provider: TravelProvider, cache: SearchCache, clock: Clock
) -> ResultGroup:
    cached = cache.get(query, clock.now())
    if cached is not None:
        outcome, from_cache = cached, True
    else:
        try:
            outcome = await provider.search(query)
        except ProviderError as exc:
            logger.warning(
                "search_failed",
                category=query.category,
                destination=query.destination,
                error=type(exc).__name__,
                provider_request_id=exc.request_id,
            )
            return ResultGroup(
                destination=query.destination,
                status=SearchStatus.FAILED,
                searched_at=None,
                cached=False,
                retry_after=exc.retry_after if isinstance(exc, ProviderRateLimited) else None,
                error_message=exc.message,
                provider_request_id=exc.request_id,
            )
        cache.put(query, outcome, clock.now())
        from_cache = False

    if outcome.partial:
        status = SearchStatus.PARTIAL
    elif not outcome.offers:
        status = SearchStatus.EMPTY
    else:
        status = SearchStatus.COMPLETE
    return ResultGroup(
        destination=query.destination,
        status=status,
        searched_at=outcome.searched_at,
        cached=from_cache,
        offers=outcome.offers,
        warnings=outcome.warnings,
    )
