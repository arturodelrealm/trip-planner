import { useState } from 'react'

import { ACTIVE_BOOKING_STATUSES, PriceBasis, TripRole } from '../constants'
import { itineraryErrorMessage, useItinerary, useRemoveItem } from '../hooks/useItinerary'
import { formatInstant } from '../lib/dates'
import { formatMoney } from '../lib/money'
import type { ItineraryItem } from '../services/itinerary'
import { BookingSection } from './BookingSection'

const BASIS_LABELS: Record<PriceBasis, string> = {
  [PriceBasis.Estimate]: 'Estimate',
  [PriceBasis.ExpiredEstimate]: 'Expired estimate',
  [PriceBasis.Confirmed]: 'Confirmed',
  [PriceBasis.Pending]: 'Pending',
  [PriceBasis.Unknown]: 'Unknown',
}

const QUOTE_BASES: readonly PriceBasis[] = [PriceBasis.Estimate, PriceBasis.ExpiredEstimate]

function hasActiveBooking(item: ItineraryItem): boolean {
  const [current] = item.bookings
  return current !== undefined && ACTIVE_BOOKING_STATUSES.includes(current.status)
}

/** The trip's shared plan. Editing controls are shown to editors and organizers; the server
 * enforces the same rule on every request. */
export function ItineraryPanel({ tripId, role }: { tripId: string; role: TripRole }) {
  const itinerary = useItinerary(tripId)
  const removeItem = useRemoveItem(tripId)
  const [saved, setSaved] = useState<string | null>(null)
  const canEdit = role !== TripRole.Viewer

  if (itinerary.isPending) return <p className="muted">Loading itinerary…</p>
  if (itinerary.isError) {
    return (
      <p role="alert" className="error">
        Could not load the itinerary: {itinerary.error.message}
      </p>
    )
  }

  const { items, issues, trip_version: version } = itinerary.data

  function remove(item: ItineraryItem) {
    setSaved(null)
    removeItem.mutate(
      { itemId: item.id, expected_version: version },
      { onSuccess: () => setSaved(`Removed “${item.offer.title}”.`) },
    )
  }

  return (
    <section aria-labelledby="itinerary-heading">
      <h2 id="itinerary-heading">Itinerary</h2>
      {saved && <p role="status">{saved}</p>}
      {removeItem.error && (
        <p role="alert" className="error">
          Not saved: {itineraryErrorMessage(removeItem.error)}
        </p>
      )}
      {items.length === 0 ? (
        <p>No options selected yet. Add options from the search results below.</p>
      ) : (
        <ol aria-label="Itinerary items">
          {items.map((item) => (
            <li key={item.id} className="offer">
              <ItemView item={item} />
              <BookingSection tripId={tripId} item={item} canEdit={canEdit} />
              {canEdit && !hasActiveBooking(item) && (
                <p>
                  <button
                    type="button"
                    disabled={removeItem.isPending}
                    onClick={() => remove(item)}
                    aria-label={`Remove “${item.offer.title}”`}
                  >
                    Remove
                  </button>
                </p>
              )}
            </li>
          ))}
        </ol>
      )}
      <p>
        Estimated total:{' '}
        <strong>{formatMoney(itinerary.data.estimated_total, itinerary.data.currency)}</strong>{' '}
        <span className="muted">(sum of the latest quotes; an estimate, not a confirmed cost)</span>
      </p>
      <h3>Things to check</h3>
      {issues.length === 0 ? (
        <p>No issues found.</p>
      ) : (
        <ul aria-label="Itinerary issues">
          {issues.map((issue, index) => (
            <li key={index}>
              {issue.message}
              {issue.dates.length > 0 && ` Nights: ${issue.dates.join(', ')}.`}
            </li>
          ))}
        </ul>
      )}
      <details>
        <summary>How schedules are checked</summary>
        <ul aria-label="Scheduling rules">
          <li>Items are listed by start time, so the plan reads in order.</li>
          <li>
            Times are compared as exact instants, each shown in its local offset. Items that end
            exactly when the next one starts do not conflict.
          </li>
          <li>
            Transport and activities conflict with each other when they overlap; two stays conflict
            when they share a night. A stay never conflicts with transport or an activity.
          </li>
          <li>Travel time between places and transfer rules are not checked.</li>
          <li>
            Each night of the trip, from the first day to the night before the last day, needs a
            stay. Dates are the local dates of each item.
          </li>
          <li>
            Prices are the provider’s latest quotes for the whole party and option. They expire at
            their “valid until” time and are checked again before booking.
          </li>
        </ul>
      </details>
    </section>
  )
}

function ItemView({ item }: { item: ItineraryItem }) {
  const { offer } = item
  const expired = item.price_basis === PriceBasis.ExpiredEstimate
  // A booked or in-flight item is priced at the terms accepted for its current booking.
  const [current] = item.bookings
  const quoted = QUOTE_BASES.includes(item.price_basis) || current === undefined
  const price = quoted ? offer.price : current.accepted_price
  return (
    <>
      <strong>{offer.title}</strong>{' '}
      <span className="muted">
        ({offer.category}, {offer.provider_id})
      </span>
      <p>
        {offer.origin && `${offer.origin} → `}
        {offer.destination}, {formatInstant(offer.starts_at)} – {formatInstant(offer.ends_at)},{' '}
        {offer.travelers} traveler(s)
      </p>
      <p>
        <span className="badge">{BASIS_LABELS[item.price_basis]}</span>{' '}
        {formatMoney(price, offer.currency)} total{!quoted && ' (accepted)'}
        {!offer.available && ' · Unavailable at last quote'}
      </p>
      <p className="muted">
        Quoted at {formatInstant(item.quoted_at)};{' '}
        {expired ? 'price was valid until' : 'price valid until'} {formatInstant(offer.valid_until)}
      </p>
    </>
  )
}
