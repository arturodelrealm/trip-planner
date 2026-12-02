import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { createTrip, getTrip, listTrips, type Trip, type TripCreate } from '../services/trips'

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
