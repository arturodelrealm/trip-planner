import { Link } from 'react-router'

import { useTrips } from '../hooks/useTrips'
import { Paths } from '../routes'

export function TripsPage() {
  const trips = useTrips()

  return (
    <>
      <div className="page-title">
        <h1>Your trips</h1>
        <Link to={Paths.newTrip} className="button">
          New trip
        </Link>
      </div>
      {trips.isPending && <p className="muted">Loading trips…</p>}
      {trips.isError && (
        <p role="alert" className="error">
          Could not load trips: {trips.error.message}
        </p>
      )}
      {trips.data?.length === 0 && (
        <p className="muted">You have no trips yet. Create one to start planning.</p>
      )}
      {trips.data && trips.data.length > 0 && (
        <ul className="trip-list">
          {trips.data.map((trip) => (
            <li key={trip.id}>
              <Link to={Paths.trip(trip.id)}>{trip.name}</Link>
              <span>{trip.destinations.join(', ')}</span>
              <span className="muted">
                {trip.starts_on} → {trip.ends_on}
              </span>
              <span className="badge" data-status={trip.role}>
                {trip.role}
              </span>
            </li>
          ))}
        </ul>
      )}
    </>
  )
}
