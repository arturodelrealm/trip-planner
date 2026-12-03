import { BookingStatus } from '../constants'
import type { Booking } from '../services/bookings'

/** A step this overdue (twice the worker's lease) means no job is working on the booking. */
export const STALLED_AFTER_MS = 10 * 60 * 1000

const UNRESOLVED: readonly BookingStatus[] = [
  BookingStatus.Submitting,
  BookingStatus.Unknown,
  BookingStatus.Pending,
]

/** True while the worker will take the booking's next step on its own. */
export function nextStepScheduled(booking: Booking, now: number = Date.now()): boolean {
  return (
    booking.next_check_at !== null && Date.parse(booking.next_check_at) > now - STALLED_AFTER_MS
  )
}

/** The booking may still change on its own: it is unresolved and a step is scheduled. */
export function isInFlight(booking: Booking, now: number = Date.now()): boolean {
  return UNRESOLVED.includes(booking.status) && nextStepScheduled(booking, now)
}

/** Unresolved with nothing scheduled: automatic checks ran out or stopped. The server decides
 * for certain; this only decides whether to offer the button. */
export function canCheckAgain(booking: Booking, now: number = Date.now()): boolean {
  return UNRESOLVED.includes(booking.status) && !nextStepScheduled(booking, now)
}
