import { useState, type FormEvent } from 'react'

import { SearchCategory, SearchStatus } from '../constants'
import { useSearch } from '../hooks/useSearch'
import { formatInstant, isPast } from '../lib/dates'
import { formErrors } from '../lib/formErrors'
import { formatMoney } from '../lib/money'
import type { Offer, ResultGroup, SearchRequest } from '../services/search'
import type { Trip } from '../services/trips'
import { Field } from './Field'

const CATEGORY_LABELS: Record<SearchCategory, string> = {
  [SearchCategory.Transport]: 'Transport',
  [SearchCategory.Accommodation]: 'Accommodation',
  [SearchCategory.Activity]: 'Activities',
}

const SEARCH_FIELDS = ['origin', 'starts_on', 'ends_on', 'travelers', 'destination'] as const

/** Search provider options for a trip. Open to every participant; results are estimates. */
export function SearchPanel({ trip }: { trip: Trip }) {
  const search = useSearch(trip.id)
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
      <form aria-label="Search options" onSubmit={handleSubmit}>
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
            <ResultGroupView key={group.destination} group={group} />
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

function ResultGroupView({ group }: { group: ResultGroup }) {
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
            <OfferView key={offer.id} offer={offer} />
          ))}
        </ul>
      )}
    </section>
  )
}

function OfferView({ offer }: { offer: Offer }) {
  const expired = isPast(offer.valid_until)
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
        <span className="badge">{expired ? 'Expired estimate' : 'Estimate'}</span>{' '}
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
    </li>
  )
}
