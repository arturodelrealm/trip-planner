import { useState } from 'react'

import { ACTIVE_BOOKING_STATUSES, PriceBasis, TripRole } from '../constants'
import { useItinerary, useRemoveItem } from '../hooks/useItinerary'
import { formatInstant } from '../lib/dates'
import { formatMoney } from '../lib/money'
import type { Budget, ItineraryItem } from '../services/itinerary'
import { BookingSection } from './BookingSection'
import { SaveError } from './SaveError'

const BASIS_LABELS: Record<PriceBasis, string> = {
  [PriceBasis.Estimate]: 'Estimate',
  [PriceBasis.ExpiredEstimate]: 'Expired estimate',
  [PriceBasis.Confirmed]: 'Confirmed',
  [PriceBasis.Pending]: 'Pending',
  [PriceBasis.Unknown]: 'Unknown',
}

const ACCEPTED_LABELS: Partial<Record<PriceBasis, string>> = {
  [PriceBasis.Confirmed]: 'Booked at',
  [PriceBasis.Pending]: 'Accepted at',
  [PriceBasis.Unknown]: 'Accepted at',
}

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

  // Removing again only makes sense while the item is still there and removable.
  const reapplyTarget = items.find(
    (item) => item.id === removeItem.variables?.itemId && !hasActiveBooking(item),
  )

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
        <SaveError
          error={removeItem.error}
          currentVersion={version}
          onReapply={reapplyTarget ? () => remove(reapplyTarget) : undefined}
          busy={removeItem.isPending}
        />
      )}
      {items.length === 0 ? (
        <p>No options selected yet. Add options from the Search options tab.</p>
      ) : (
        <ol aria-label="Itinerary items" className="item-list">
          {items.map((item) => (
            <li key={item.id} className="offer">
              <ItemView item={item} />
              <BookingSection tripId={tripId} item={item} canEdit={canEdit} />
              {canEdit && !hasActiveBooking(item) && (
                <p>
                  <button
                    type="button"
                    className="danger"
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
      <BudgetView budget={itinerary.data.budget} />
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
        </ul>
      </details>
      <details>
        <summary>How prices are counted</summary>
        <ul aria-label="Pricing rules">
          <li>
            Booked and in-progress items count at the price accepted for their booking; other items
            count at their latest quote, which is an estimate and is checked again before booking.
          </li>
          <li>Expired estimates still count at their last quote until the item is reviewed.</li>
          <li>
            Every price is the total for the whole party and option; nothing is multiplied by nights
            or travelers.
          </li>
          <li>
            Totals are exact sums in USD. The per-traveler figure is rounded half up to the cent for
            display and is never added up.
          </li>
        </ul>
      </details>
    </section>
  )
}

function ItemView({ item }: { item: ItineraryItem }) {
  const { offer } = item
  const expired = item.price_basis === PriceBasis.ExpiredEstimate
  const accepted = ACCEPTED_LABELS[item.price_basis]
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
        <span className="badge" data-status={item.price_basis}>
          {BASIS_LABELS[item.price_basis]}
        </span>{' '}
        {accepted ? `${accepted} ` : ''}
        {formatMoney(item.price, offer.currency)} total
        {accepted &&
          item.price !== offer.price &&
          ` (last quote ${formatMoney(offer.price, offer.currency)}, ${formatInstant(item.quoted_at)})`}
        {!offer.available && ' · Unavailable at last quote'}
      </p>
      <p className="muted">
        Quoted at {formatInstant(item.quoted_at)};{' '}
        {expired ? 'price was valid until' : 'price valid until'} {formatInstant(offer.valid_until)}
      </p>
    </>
  )
}

function BudgetView({ budget }: { budget: Budget }) {
  const money = (amount: string) => formatMoney(amount, budget.currency)
  return (
    <>
      <h3>Budget</h3>
      <dl aria-label="Budget" className="budget">
        <div>
          <dt>Budget</dt>
          <dd>{money(budget.budget_amount)}</dd>
        </div>
        <div className="highlight">
          <dt>Projected total</dt>
          <dd>
            <strong>{money(budget.projected_total)}</strong>
          </dd>
        </div>
        <div>
          <dt>Budget remaining</dt>
          <dd>{money(budget.budget_remaining)}</dd>
        </div>
        <div>
          <dt>Confirmed</dt>
          <dd>{money(budget.confirmed)}</dd>
        </div>
        <div>
          <dt>Pending</dt>
          <dd>{money(budget.pending)}</dd>
        </div>
        <div>
          <dt>Unknown outcome</dt>
          <dd>{money(budget.unknown)}</dd>
        </div>
        <div>
          <dt>Estimates</dt>
          <dd>{money(budget.estimate)}</dd>
        </div>
        <div>
          <dt>Expired estimates</dt>
          <dd>{money(budget.expired_estimate)}</dd>
        </div>
        <div>
          <dt>Outstanding estimates</dt>
          <dd>{money(budget.outstanding_estimates)}</dd>
        </div>
        <div>
          <dt>Per traveler</dt>
          <dd>
            about {money(budget.projected_per_traveler)}{' '}
            <span className="muted">(display only; totals are exact)</span>
          </dd>
        </div>
      </dl>
    </>
  )
}
