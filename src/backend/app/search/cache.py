from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Annotated

from cachetools import LRUCache
from fastapi import Depends, Request

from app.provider.interface import SearchOutcome, SearchQuery

# Bounds memory; entries also expire by age, measured with the injected clock.
MAX_ENTRIES = 1024


@dataclass(frozen=True)
class CachedOutcome:
    outcome: SearchOutcome
    stored_at: datetime


class SearchCache:
    """Short-lived, per-process cache of successful provider answers, keyed by the
    normalized query. Results depend only on the query, never on the trip or the user."""

    def __init__(self, ttl_seconds: int) -> None:
        self._ttl = timedelta(seconds=ttl_seconds)
        self._entries: LRUCache[SearchQuery, CachedOutcome] = LRUCache(maxsize=MAX_ENTRIES)

    def get(self, query: SearchQuery, now: datetime) -> SearchOutcome | None:
        entry = self._entries.get(_key(query))
        if entry is None or now - entry.stored_at >= self._ttl:
            return None
        return entry.outcome

    def put(self, query: SearchQuery, outcome: SearchOutcome, now: datetime) -> None:
        if self._ttl:
            self._entries[_key(query)] = CachedOutcome(outcome, now)


def _key(query: SearchQuery) -> SearchQuery:
    # The provider matches names ignoring case, so differently cased queries share a result.
    return replace(
        query,
        destination=query.destination.strip().casefold(),
        origin=query.origin.strip().casefold() if query.origin else None,
    )


def get_search_cache(request: Request) -> SearchCache:
    cache: SearchCache = request.app.state.search_cache
    return cache


SearchCacheDep = Annotated[SearchCache, Depends(get_search_cache)]
