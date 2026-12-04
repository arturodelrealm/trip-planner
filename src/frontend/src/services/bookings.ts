import type { BookingStatus, Currency, ReviewField } from '../constants'
import { apiFetch } from './api'
import type { Offer } from './search'

/** A booking attempt with the terms the user accepted for it. Only `confirmed` is booked. */
export interface Booking {
  id: string
  trip_id: string
  /** Null once the item was removed; the attempt stays in the history. */
  item_id: string | null
  intent_id: string
  offer_id: string
  status: BookingStatus
  /** Decimal string: the accepted total, never recomputed. */
  accepted_price: string
  currency: Currency
  accepted_revision: string
  offer: Offer
  provider_booking_id: string | null
  failure_code: string | null
  failure_message: string | null
  /** When the next automatic check runs; null when none is scheduled. */
  next_check_at: string | null
  created_at: string
  updated_at: string
}

export interface Schedule {
  starts_at: string
  ends_at: string
}

export interface TermChange {
  field: ReviewField
  previous: string | boolean | Schedule
  current: string | boolean | Schedule
}

/** The offer's live terms next to the item's quote. Still an estimate until booked. */
export interface BookingReview {
  item_id: string
  offer: Offer
  quoted: { price: string; revision: string; valid_until: string; available: boolean }
  changes: TermChange[]
  requires_acceptance: boolean
  can_book: boolean
  reviewed_at: string
}

export interface BookingCreate {
  intent_id: string
  item_id: string
  offer_id: string
  revision: string
  price: string
}

function tripPath(tripId: string): string {
  return `/trips/${encodeURIComponent(tripId)}`
}

export function reviewBooking(tripId: string, itemId: string): Promise<BookingReview> {
  return apiFetch<BookingReview>(
    `${tripPath(tripId)}/items/${encodeURIComponent(itemId)}/booking-review`,
    { method: 'POST' },
  )
}

export function requestBooking(tripId: string, body: BookingCreate): Promise<Booking> {
  return apiFetch<Booking>(`${tripPath(tripId)}/bookings`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function checkBookingAgain(tripId: string, bookingId: string): Promise<Booking> {
  return apiFetch<Booking>(`${tripPath(tripId)}/bookings/${encodeURIComponent(bookingId)}/check`, {
    method: 'POST',
  })
}
