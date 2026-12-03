import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { BookingStatus, ErrorCode } from '../constants'
import { ApiError } from '../services/api'
import {
  addItem,
  getItinerary,
  removeItem,
  type ItemCreate,
  type ItemRemoval,
  type Itinerary,
} from '../services/itinerary'
import { tripKeys } from './useTrips'

export const itineraryKeys = {
  detail: (tripId: string) => [...tripKeys.detail(tripId), 'itinerary'] as const,
}

export const BOOKING_POLL_MS = 3000

/** True while a current booking may still change on its own: it is being sent, or a check is
 * scheduled. An unresolved booking with no check scheduled waits for "Check again". */
export function hasBookingInFlight(itinerary: Itinerary | undefined): boolean {
  return (itinerary?.items ?? []).some(({ bookings: [current] }) => {
    if (current === undefined) return false
    if (current.status === BookingStatus.Submitting) return true
    const unresolved =
      current.status === BookingStatus.Pending || current.status === BookingStatus.Unknown
    return unresolved && current.next_check_at !== null
  })
}

export function useItinerary(tripId: string) {
  return useQuery({
    queryKey: itineraryKeys.detail(tripId),
    queryFn: () => getItinerary(tripId),
    refetchInterval: (query) => (hasBookingInFlight(query.state.data) ? BOOKING_POLL_MS : false),
  })
}

function useItineraryMutation<Variables>(
  tripId: string,
  mutationFn: (tripId: string, variables: Variables) => Promise<Itinerary>,
) {
  const queryClient = useQueryClient()
  return useMutation<Itinerary, Error, Variables>({
    mutationFn: (variables) => mutationFn(tripId, variables),
    onSuccess: (itinerary) => {
      // The response is the itinerary as saved; the trip's version changed with it.
      queryClient.setQueryData(itineraryKeys.detail(tripId), itinerary)
      void queryClient.invalidateQueries({ queryKey: tripKeys.detail(tripId), exact: true })
    },
    onError: (error) => {
      // Someone else changed the trip: reload the trip, its members, and its itinerary.
      if (error instanceof ApiError && error.code === ErrorCode.VersionConflict) {
        void queryClient.invalidateQueries({ queryKey: tripKeys.detail(tripId) })
      }
    },
  })
}

export function useAddItem(tripId: string) {
  return useItineraryMutation<ItemCreate>(tripId, addItem)
}

export function useRemoveItem(tripId: string) {
  return useItineraryMutation<ItemRemoval>(tripId, removeItem)
}

/** A write error as the user should read it. */
export function itineraryErrorMessage(error: Error): string {
  if (error instanceof ApiError && error.code === ErrorCode.VersionConflict) {
    return `${error.message} The itinerary has been reloaded; review it and reapply your change.`
  }
  return error.message
}
