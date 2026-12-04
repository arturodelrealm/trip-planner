import { useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router'

import { TripFields } from '../components/TripFields'
import { useCreateTrip } from '../hooks/useTrips'
import { formErrors } from '../lib/formErrors'
import { EMPTY_TRIP_FORM, toTripCreate, TRIP_FORM_FIELDS } from '../lib/tripForm'
import { Paths } from '../routes'

export function NewTripPage() {
  const navigate = useNavigate()
  const createTrip = useCreateTrip()
  const [values, setValues] = useState(EMPTY_TRIP_FORM)

  const { fields, formMessages } = formErrors(createTrip.error, TRIP_FORM_FIELDS)

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    createTrip.mutate(toTripCreate(values), {
      onSuccess: (trip) => navigate(Paths.trip(trip.id)),
    })
  }

  return (
    <>
      <h1>New trip</h1>
      {/* The backend owns validation; its field messages are shown next to each field. */}
      <form noValidate onSubmit={handleSubmit} className="card form-card">
        <TripFields values={values} onChange={setValues} fields={fields} />

        {formMessages.length > 0 && (
          <div role="alert" className="error">
            <p>The trip was not saved.</p>
            <ul>
              {formMessages.map((message) => (
                <li key={message}>{message}</li>
              ))}
            </ul>
          </div>
        )}

        <div className="row">
          <button type="submit" disabled={createTrip.isPending}>
            {createTrip.isPending ? 'Saving…' : 'Create trip'}
          </button>
          <Link to={Paths.trips}>Cancel</Link>
        </div>
      </form>
    </>
  )
}
