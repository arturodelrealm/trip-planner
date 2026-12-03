import { useMutation } from '@tanstack/react-query'

import { searchTrip, type SearchRequest, type SearchResult } from '../services/search'

/** A search is a request for fresh estimates, not cached server state: run it on demand. */
export function useSearch(tripId: string) {
  return useMutation<SearchResult, Error, SearchRequest>({
    mutationFn: (request) => searchTrip(tripId, request),
  })
}
