import { Link, useParams } from 'react-router'

import { AssistantPanel } from '../components/AssistantPanel'
import { DocumentsPanel } from '../components/DocumentsPanel'
import { ItineraryPanel } from '../components/ItineraryPanel'
import { MembersSection } from '../components/MembersSection'
import { SearchPanel } from '../components/SearchPanel'
import { TripDetailsEditor } from '../components/TripDetailsEditor'
import { TripRole } from '../constants'
import { useTrip } from '../hooks/useTrips'
import { formatMoney } from '../lib/money'
import { Paths } from '../routes'
import { ApiError } from '../services/api'

export function TripPage() {
  const { tripId = '' } = useParams()
  const trip = useTrip(tripId)

  if (trip.isPending) return <p className="muted">Loading trip…</p>
  if (trip.isError) {
    const notFound = trip.error instanceof ApiError && trip.error.status === 404
    return (
      <>
        <p role="alert" className="error">
          {notFound ? 'Trip not found.' : `Could not load the trip: ${trip.error.message}`}
        </p>
        <Link to={Paths.trips}>Back to your trips</Link>
      </>
    )
  }

  const { data } = trip
  return (
    <>
      <h1>{data.name}</h1>
      <dl className="details">
        <dt>Destinations</dt>
        <dd>
          <ol aria-label="Destinations">
            {data.destinations.map((destination, index) => (
              <li key={index}>{destination}</li>
            ))}
          </ol>
        </dd>
        <dt>Dates</dt>
        <dd>
          {data.starts_on} → {data.ends_on}
        </dd>
        <dt>Travelers</dt>
        <dd>{data.travelers}</dd>
        <dt>Budget</dt>
        <dd>{formatMoney(data.budget_amount, data.currency)}</dd>
        <dt>Your role</dt>
        <dd>{data.role}</dd>
        <dt>Saved version</dt>
        <dd>{data.version}</dd>
      </dl>
      {data.role === TripRole.Organizer && <TripDetailsEditor trip={data} />}
      <MembersSection tripId={data.id} role={data.role} />
      <ItineraryPanel tripId={data.id} role={data.role} />
      <SearchPanel trip={data} />
      <AssistantPanel trip={data} />
      <DocumentsPanel tripId={data.id} role={data.role} />
      <Link to={Paths.trips}>Back to your trips</Link>
    </>
  )
}
