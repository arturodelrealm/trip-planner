import { useState } from 'react'

import {
  ACTIVE_BOOKING_STATUSES,
  BookingStatus,
  ErrorCode,
  RejectionCode,
  ReviewField,
} from '../constants'
import { useCheckBookingAgain, useRequestBooking, useReviewBooking } from '../hooks/useBookings'
import { canCheckAgain, nextStepScheduled } from '../lib/bookings'
import { formatInstant } from '../lib/dates'
import { formatMoney } from '../lib/money'
import { ApiError } from '../services/api'
import type { Booking, BookingReview, Schedule, TermChange } from '../services/bookings'
import type { ItineraryItem } from '../services/itinerary'

const STATUS_LABELS: Record<BookingStatus, string> = {
  [BookingStatus.Submitting]: 'Sending',
  [BookingStatus.Unknown]: 'Unresolved',
  [BookingStatus.Pending]: 'Pending',
  [BookingStatus.Confirmed]: 'Booked',
  [BookingStatus.Failed]: 'Booking failed',
  [BookingStatus.Rejected]: 'Not booked',
}

/** What happened to a booking and what the user can do next. Only `confirmed` says booked. */
function statusText(booking: Booking): string {
  const nextCheck =
    nextStepScheduled(booking) && booking.next_check_at !== null
      ? formatInstant(booking.next_check_at)
      : null
  switch (booking.status) {
    case BookingStatus.Submitting:
      return nextCheck
        ? 'Sending to provider…'
        : 'Sending to provider stopped before an answer; check again to find out what happened.'
    case BookingStatus.Pending:
      return nextCheck
        ? `Pending at provider (next check ${nextCheck}).`
        : 'Pending at provider; automatic checks stopped.'
    case BookingStatus.Unknown:
      return nextCheck
        ? `Unresolved: checking with the provider (next check ${nextCheck}).`
        : 'Unresolved: we could not confirm the outcome with the provider.'
    case BookingStatus.Confirmed:
      return 'Booked.'
    case BookingStatus.Failed:
      // Provider messages are sentences; drop their period so the next step reads cleanly.
      return `Booking failed: ${(booking.failure_message ?? 'the supplier declined it').replace(/\.$/, '')}. Review and book again.`
    case BookingStatus.Rejected:
      switch (booking.failure_code) {
        case RejectionCode.OfferUnavailable:
          return 'Not booked: the option is no longer available.'
        case RejectionCode.OfferNotFound:
          return 'Not booked: the provider no longer offers this option. Search for another one.'
        case RejectionCode.BadRequest:
          return `Not booked: the provider refused the request (${booking.failure_message ?? 'no reason given'}).`
        default:
          return 'Not booked: the terms changed. Review the new terms.'
      }
  }
}

function isSchedule(value: TermChange['current']): value is Schedule {
  return typeof value === 'object'
}

function changeText(change: TermChange, review: BookingReview): string {
  const { previous, current } = change
  switch (change.field) {
    case ReviewField.Price:
      return `Price changed from ${formatMoney(String(previous), review.offer.currency)} to ${formatMoney(String(current), review.offer.currency)}.`
    case ReviewField.Revision:
      return 'The provider revised the terms of this option.'
    case ReviewField.Availability:
      return current ? 'The option is available again.' : 'The option is no longer available.'
    case ReviewField.Schedule:
      return isSchedule(current)
        ? `Schedule changed to ${formatInstant(current.starts_at)} – ${formatInstant(current.ends_at)}.`
        : 'The schedule changed.'
  }
}

/** The item's current booking, its earlier attempts, and the review-then-book flow. */
export function BookingSection({
  tripId,
  item,
  canEdit,
}: {
  tripId: string
  item: ItineraryItem
  canEdit: boolean
}) {
  const reviewBooking = useReviewBooking(tripId)
  const requestBooking = useRequestBooking(tripId)
  const checkAgain = useCheckBookingAgain(tripId)
  const [review, setReview] = useState<BookingReview | null>(null)
  // One intent per click on "Book": resending it after a network error cannot book twice.
  const [intentId, setIntentId] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [current, ...earlier] = item.bookings
  const active = current !== undefined && ACTIVE_BOOKING_STATUSES.includes(current.status)
  const checkAgainOffered = current !== undefined && canCheckAgain(current)

  function loadReview() {
    setIntentId(null)
    reviewBooking.mutate(item.id, { onSuccess: setReview })
  }

  function startReview() {
    setNotice(null)
    loadReview()
  }

  function book(reviewed: BookingReview) {
    const intent = intentId ?? crypto.randomUUID()
    setIntentId(intent)
    requestBooking.mutate(
      {
        intent_id: intent,
        item_id: item.id,
        offer_id: reviewed.offer.id,
        revision: reviewed.offer.revision,
        price: reviewed.offer.price,
      },
      {
        onSuccess: () => {
          setReview(null)
          setIntentId(null)
        },
        onError: (error) => {
          if (!(error instanceof ApiError)) return
          if (error.code === ErrorCode.OfferChanged || error.code === ErrorCode.OfferUnavailable) {
            setNotice(`${error.message} The current terms are shown below.`)
            loadReview()
          } else if (error.code === ErrorCode.ItemHasActiveBooking) {
            setReview(null)
          }
        },
      },
    )
  }

  const error = reviewBooking.error ?? requestBooking.error ?? checkAgain.error

  return (
    <div aria-label={`Booking of “${item.offer.title}”`}>
      {current && (
        <p>
          <span className="badge" data-status={current.status}>
            {STATUS_LABELS[current.status]}
          </span>{' '}
          {formatMoney(current.accepted_price, current.currency)} accepted · {statusText(current)}{' '}
          {canEdit && checkAgainOffered && (
            <button
              type="button"
              disabled={checkAgain.isPending}
              onClick={() => checkAgain.mutate(current.id)}
            >
              Check again
            </button>
          )}
        </p>
      )}
      {notice && <p role="status">{notice}</p>}
      {error && !notice && (
        <p role="alert" className="error">
          {error.message}
        </p>
      )}
      {canEdit && !active && review === null && (
        <p>
          <button
            type="button"
            className="primary"
            disabled={reviewBooking.isPending}
            onClick={startReview}
          >
            Review &amp; book
          </button>
        </p>
      )}
      {canEdit && review && (
        <div aria-label="Booking review" className="review">
          <p>
            Current price: <strong>{formatMoney(review.offer.price, review.offer.currency)}</strong>{' '}
            total, valid until {formatInstant(review.offer.valid_until)}.{' '}
            <span className="muted">The provider confirms the price only when it books.</span>
          </p>
          {review.changes.length > 0 && (
            <ul aria-label="Changed terms">
              {review.changes.map((change) => (
                <li key={change.field}>{changeText(change, review)}</li>
              ))}
            </ul>
          )}
          {!review.offer.available && <p className="error">This option is unavailable.</p>}
          <p>
            <button
              type="button"
              className="primary"
              disabled={!review.can_book || requestBooking.isPending}
              onClick={() => book(review)}
            >
              Book at {formatMoney(review.offer.price, review.offer.currency)}
            </button>{' '}
            <button type="button" onClick={() => setReview(null)}>
              Cancel
            </button>
          </p>
        </div>
      )}
      {earlier.length > 0 && (
        <details>
          <summary>Earlier attempts ({earlier.length})</summary>
          <ul aria-label="Earlier attempts">
            {earlier.map((booking) => (
              <li key={booking.id}>
                {STATUS_LABELS[booking.status]}:{' '}
                {formatMoney(booking.accepted_price, booking.currency)} accepted, requested{' '}
                {formatInstant(booking.created_at)}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}
