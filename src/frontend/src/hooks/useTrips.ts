import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { ErrorCode } from '../constants'
import { ApiError } from '../services/api'
import {
  createTrip,
  getTrip,
  listTrips,
  updateTrip,
  type Trip,
  type TripCreate,
  type TripUpdate,
} from '../services/trips'

export const tripKeys = {
  all: ['trips'] as const,
  detail: (tripId: string) => ['trips', tripId] as const,
}

export function useTrips() {
  return useQuery({ queryKey: tripKeys.all, queryFn: listTrips })
}

export function useTrip(tripId: string) {
  return useQuery({ queryKey: tripKeys.detail(tripId), queryFn: () => getTrip(tripId) })
}

export function useCreateTrip() {
  const queryClient = useQueryClient()
  return useMutation<Trip, Error, TripCreate>({
    mutationFn: createTrip,
    onSuccess: (trip) => {
      // The response is the trip as stored, so the detail page can show it at once.
      queryClient.setQueryData(tripKeys.detail(trip.id), trip)
      void queryClient.invalidateQueries({ queryKey: tripKeys.all, exact: true })
    },
  })
}

export function useUpdateTrip(tripId: string) {
  const queryClient = useQueryClient()
  return useMutation<Trip, Error, TripUpdate>({
    mutationFn: (trip) => updateTrip(tripId, trip),
    onSuccess: (trip) => {
      queryClient.setQueryData(tripKeys.detail(tripId), trip)
      // Dates, travelers, and budget feed the itinerary's issues and totals.
      void queryClient.invalidateQueries({ queryKey: tripKeys.detail(tripId) })
      void queryClient.invalidateQueries({ queryKey: tripKeys.all, exact: true })
    },
    onError: (error) => {
      if (error instanceof ApiError && error.code === ErrorCode.VersionConflict) {
        void queryClient.invalidateQueries({ queryKey: tripKeys.detail(tripId) })
      }
    },
  })
}
