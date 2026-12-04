import { useState, type FormEvent } from 'react'

import { useUpdateTrip } from '../hooks/useTrips'
import { formErrors } from '../lib/formErrors'
import {
  toTripCreate,
  TRIP_FORM_FIELDS,
  tripFormValues,
  type TripFormValues,
} from '../lib/tripForm'
import { ApiError } from '../services/api'
import type { Trip } from '../services/trips'
import { SaveError } from './SaveError'
import { TripFields } from './TripFields'

/** Editing the trip's details, for the organizer. After a conflict the typed values stay,
 * so the organizer can compare them with the reloaded trip and reapply them. */
export function TripDetailsEditor({ trip }: { trip: Trip }) {
  const updateTrip = useUpdateTrip(trip.id)
  const [values, setValues] = useState<TripFormValues | null>(null)
  const [saved, setSaved] = useState<string | null>(null)

  const conflict = updateTrip.error instanceof ApiError && updateTrip.error.conflict !== null
  const { fields, formMessages } = formErrors(conflict ? null : updateTrip.error, TRIP_FORM_FIELDS)

  function save(current: TripFormValues) {
    setSaved(null)
    updateTrip.mutate(
      { ...toTripCreate(current), expected_version: trip.version },
      {
        onSuccess: (stored) => {
          setValues(null)
          setSaved(`Trip details saved (version ${stored.version}).`)
        },
      },
    )
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (values) save(values)
  }

  if (values === null) {
    return (
      <div>
        {saved && <p role="status">{saved}</p>}
        <button
          type="button"
          className="primary"
          onClick={() => {
            setSaved(null)
            updateTrip.reset()
            setValues(tripFormValues(trip))
          }}
        >
          Edit trip details
        </button>
      </div>
    )
  }

  return (
    <form noValidate onSubmit={handleSubmit} aria-label="Edit trip details">
      <TripFields values={values} onChange={setValues} fields={fields} />
      {conflict && updateTrip.error ? (
        <SaveError
          error={updateTrip.error}
          currentVersion={trip.version}
          onReapply={() => save(values)}
          busy={updateTrip.isPending}
        />
      ) : (
        formMessages.length > 0 && (
          <div role="alert" className="error">
            <p>The trip details were not saved.</p>
            <ul>
              {formMessages.map((message) => (
                <li key={message}>{message}</li>
              ))}
            </ul>
          </div>
        )
      )}
      <div className="row">
        <button type="submit" disabled={updateTrip.isPending}>
          {updateTrip.isPending ? 'Saving…' : 'Save details'}
        </button>
        <button type="button" onClick={() => setValues(null)}>
          Cancel
        </button>
      </div>
    </form>
  )
}
