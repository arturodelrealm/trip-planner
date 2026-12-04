import { useState, type FormEvent } from 'react'

import { PriceBasis, SearchCategory, SearchStatus, TripRole } from '../constants'
import { useAddItem, useItinerary } from '../hooks/useItinerary'
import { useSearch } from '../hooks/useSearch'
import { formatInstant, isPast } from '../lib/dates'
import { formErrors } from '../lib/formErrors'
import { formatMoney } from '../lib/money'
import type { Offer, ResultGroup, SearchRequest } from '../services/search'
import type { Trip } from '../services/trips'
import { Field } from './Field'
import { SaveError } from './SaveError'

const CATEGORY_LABELS: Record<SearchCategory, string> = {
  [SearchCategory.Transport]: 'Transport',
  [SearchCategory.Accommodation]: 'Accommodation',
  [SearchCategory.Activity]: 'Activities',
}

const SEARCH_FIELDS = ['origin', 'starts_on', 'ends_on', 'travelers', 'destination'] as const

/** What happened to the last "Add to itinerary" click, shown next to that offer. */
interface AddOutcome {
  offerId: string
  message: string
  error: Error | null
}

/** Adding an offer, for editors and organizers; absent for viewers. */
interface AddControls {
  addedOfferIds: Set<string>
  busy: boolean
  outcome: AddOutcome | null
  version: number
  add: (offer: Offer) => void
}

function useAddControls(trip: Trip): AddControls | null {
  const itinerary = useItinerary(trip.id)
  const addItem = useAddItem(trip.id)
  const [outcome, setOutcome] = useState<AddOutcome | null>(null)
  if (trip.role === TripRole.Viewer || !itinerary.data) return null

  const version = itinerary.data.trip_version
  return {
    addedOfferIds: new Set(itinerary.data.items.map((item) => item.offer.id)),
    busy: addItem.isPending,
    outcome,
    version,
    add: (offer) => {
      setOutcome(null)
      addItem.mutate(
        { offer_id: offer.id, expected_version: version },
        {
          onSuccess: (saved) => {
            // The server stores the provider's current price, which may differ from the search.
            const item = saved.items.find((candidate) => candidate.offer.id === offer.id)
            const price = item?.offer.price ?? offer.price
            const message =
              price === offer.price
                ? 'Added to the itinerary.'
                : `Added to the itinerary. The price was updated from ${formatMoney(offer.price, offer.currency)} to ${formatMoney(price, offer.currency)}.`
            setOutcome({ offerId: offer.id, message, error: null })
          },
          onError: (error) => setOutcome({ offerId: offer.id, message: '', error }),
        },
      )
    },
  }
}

/** Search provider options for a trip. Open to every participant; results are estimates. */
export function SearchPanel({ trip }: { trip: Trip }) {
  const search = useSearch(trip.id)
  const addControls = useAddControls(trip)
  const [category, setCategory] = useState<SearchCategory>(SearchCategory.Accommodation)
  const [destination, setDestination] = useState('')
  const [origin, setOrigin] = useState('')
  const [startsOn, setStartsOn] = useState(trip.starts_on)
  const [endsOn, setEndsOn] = useState(trip.ends_on)
  const [travelers, setTravelers] = useState(String(trip.travelers))
  const { fields, formMessages } = formErrors(search.error, SEARCH_FIELDS)
  const isTransport = category === SearchCategory.Transport

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const request: SearchRequest = {
      category,
      starts_on: startsOn,
      ends_on: endsOn,
      travelers: Number(travelers),
    }
    if (destination) request.destination = destination
    if (isTransport) request.origin = origin
    search.mutate(request)
  }

  return (
    <section aria-labelledby="search-heading">
      <h2 id="search-heading">Search options</h2>
      <form aria-label="Search options" className="search-form" onSubmit={handleSubmit}>
        <label>
          Category
          <select
            value={category}
            onChange={(event) => setCategory(event.target.value as SearchCategory)}
          >
            {Object.values(SearchCategory).map((value) => (
              <option key={value} value={value}>
                {CATEGORY_LABELS[value]}
              </option>
            ))}
          </select>
        </label>
        <label>
          Destination
          <select value={destination} onChange={(event) => setDestination(event.target.value)}>
            <option value="">All trip destinations</option>
            {trip.destinations.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </label>
        {isTransport && (
          <Field
            label="Origin"
            value={origin}
            onChange={(event) => setOrigin(event.target.value)}
            error={fields.origin}
            required
          />
        )}
        <Field
          label="From"
          type="date"
          value={startsOn}
          onChange={(event) => setStartsOn(event.target.value)}
          error={fields.starts_on}
        />
        <Field
          label="To"
          type="date"
          value={endsOn}
          onChange={(event) => setEndsOn(event.target.value)}
          error={fields.ends_on}
        />
        <Field
          label="Travelers"
          type="number"
          min={1}
          max={20}
          value={travelers}
          onChange={(event) => setTravelers(event.target.value)}
          error={fields.travelers}
        />
        {formMessages.map((message) => (
          <p key={message} role="alert" className="error">
            {message}
          </p>
        ))}
        <button type="submit" disabled={search.isPending}>
          {search.isPending ? 'Searching…' : 'Search'}
        </button>
      </form>
      {search.data && (
        <>
          <p className="muted">
            Prices are estimates from the provider for the whole party and option. They are not
            bookings and are not guaranteed until booked.
          </p>
          {search.data.results.map((group) => (
            <ResultGroupView key={group.destination} group={group} addControls={addControls} />
          ))}
        </>
      )}
    </section>
  )
}

function StatusLine({ group }: { group: ResultGroup }) {
  switch (group.status) {
    case SearchStatus.Complete:
      return <p>Complete search: {group.offers.length} option(s) found.</p>
    case SearchStatus.Partial:
      return (
        <div role="status">
          <p>Partial results: some suppliers did not respond, so options may be missing.</p>
          <ul aria-label="Supplier warnings">
            {group.warnings.map((warning) => (
              <li key={warning.provider_id}>
                {warning.provider_id}: {warning.message}
              </li>
            ))}
          </ul>
        </div>
      )
    case SearchStatus.Empty:
      return <p>No options found for these dates and travelers.</p>
    case SearchStatus.Failed:
      return (
        <p role="alert" className="error">
          Search failed: {group.error_message ?? 'the provider did not answer.'}
          {group.retry_after !== null && ` Try again in ${group.retry_after} seconds.`}
        </p>
      )
  }
}

function ResultGroupView({
  group,
  addControls,
}: {
  group: ResultGroup
  addControls: AddControls | null
}) {
  return (
    <section aria-label={`Results for ${group.destination}`} className="result-group">
      <h3>{group.destination}</h3>
      <StatusLine group={group} />
      {group.searched_at && (
        <p className="muted">
          Searched at {formatInstant(group.searched_at)}
          {group.cached && ' (cached result from a recent identical search)'}
        </p>
      )}
      {group.offers.length > 0 && (
        <ul aria-label={`Options in ${group.destination}`}>
          {group.offers.map((offer) => (
            <OfferView key={offer.id} offer={offer} addControls={addControls} />
          ))}
        </ul>
      )}
    </section>
  )
}

function OfferView({ offer, addControls }: { offer: Offer; addControls: AddControls | null }) {
  const expired = isPast(offer.valid_until)
  const outcome = addControls?.outcome?.offerId === offer.id ? addControls.outcome : null
  return (
    <li className="offer">
      <strong>{offer.title}</strong> <span className="muted">({offer.provider_id})</span>
      <p>{offer.description}</p>
      <p>
        {offer.origin && `${offer.origin} → ${offer.destination}, `}
        {formatInstant(offer.starts_at)} – {formatInstant(offer.ends_at)}, {offer.travelers}{' '}
        traveler(s)
      </p>
      <p>
        <span
          className="badge"
          data-status={expired ? PriceBasis.ExpiredEstimate : PriceBasis.Estimate}
        >
          {expired ? 'Expired estimate' : 'Estimate'}
        </span>{' '}
        {formatMoney(offer.price, offer.currency)} total
        {' · '}
        {offer.available ? 'Available' : 'Unavailable'}
      </p>
      <p className="muted">
        {expired ? 'Price was valid until' : 'Price valid until'} {formatInstant(offer.valid_until)}
      </p>
      {offer.restrictions.length > 0 && (
        <ul aria-label="Restrictions">
          {offer.restrictions.map((restriction) => (
            <li key={restriction}>{restriction}</li>
          ))}
        </ul>
      )}
      {addControls &&
        offer.available &&
        (addControls.addedOfferIds.has(offer.id) ? (
          <p className="muted">In the itinerary</p>
        ) : (
          <button
            type="button"
            className="primary"
            disabled={addControls.busy}
            onClick={() => addControls.add(offer)}
            aria-label={`Add “${offer.title}” to the itinerary`}
          >
            Add to itinerary
          </button>
        ))}
      {outcome &&
        addControls &&
        (outcome.error ? (
          <SaveError
            error={outcome.error}
            lead="Not added"
            currentVersion={addControls.version}
            onReapply={
              addControls.addedOfferIds.has(offer.id) ? undefined : () => addControls.add(offer)
            }
            busy={addControls.busy}
          />
        ) : (
          <p role="status">{outcome.message}</p>
        ))}
    </li>
  )
}
