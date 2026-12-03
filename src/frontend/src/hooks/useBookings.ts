import { useMutation, useQueryClient } from '@tanstack/react-query'

import {
  checkBookingAgain,
  requestBooking,
  reviewBooking,
  type Booking,
  type BookingCreate,
} from '../services/bookings'
import { itineraryKeys } from './useItinerary'

export function useReviewBooking(tripId: string) {
  return useMutation({ mutationFn: (itemId: string) => reviewBooking(tripId, itemId) })
}

/** Booking writes change what the itinerary shows; reload it whatever the outcome. */
function useBookingMutation<Variables>(
  tripId: string,
  mutationFn: (tripId: string, variables: Variables) => Promise<Booking>,
) {
  const queryClient = useQueryClient()
  return useMutation<Booking, Error, Variables>({
    mutationFn: (variables) => mutationFn(tripId, variables),
    onSettled: () => queryClient.invalidateQueries({ queryKey: itineraryKeys.detail(tripId) }),
  })
}

export function useRequestBooking(tripId: string) {
  return useBookingMutation<BookingCreate>(tripId, requestBooking)
}

export function useCheckBookingAgain(tripId: string) {
  return useBookingMutation<string>(tripId, checkBookingAgain)
}
