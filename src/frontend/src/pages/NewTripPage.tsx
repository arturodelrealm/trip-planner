import { useId, useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router'

import { Field } from '../components/Field'
import { useCreateTrip } from '../hooks/useTrips'
import { formErrors } from '../lib/formErrors'
import { Paths } from '../routes'

const FORM_FIELDS = [
  'name',
  'destinations',
  'starts_on',
  'ends_on',
  'travelers',
  'budget_amount',
] as const

export function NewTripPage() {
  const navigate = useNavigate()
  const createTrip = useCreateTrip()
  const destinationsErrorId = useId()
  const [name, setName] = useState('')
  const [destinations, setDestinations] = useState([''])
  const [startsOn, setStartsOn] = useState('')
  const [endsOn, setEndsOn] = useState('')
  const [travelers, setTravelers] = useState('')
  const [budget, setBudget] = useState('')

  const { fields, formMessages } = formErrors(createTrip.error, FORM_FIELDS)

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    createTrip.mutate(
      {
        name,
        destinations,
        starts_on: startsOn,
        ends_on: endsOn,
        travelers: travelers === '' ? null : Number(travelers),
        budget_amount: budget,
      },
      { onSuccess: (trip) => navigate(Paths.trip(trip.id)) },
    )
  }

  return (
    <>
      <h1>New trip</h1>
      {/* The backend owns validation; its field messages are shown next to each field. */}
      <form noValidate onSubmit={handleSubmit}>
        <Field
          label="Trip name"
          error={fields.name}
          value={name}
          onChange={(event) => setName(event.target.value)}
        />

        <fieldset aria-describedby={fields.destinations ? destinationsErrorId : undefined}>
          <legend>Destinations</legend>
          {destinations.map((destination, index) => (
            <div key={index} className="row">
              <input
                aria-label={`Destination ${index + 1}`}
                value={destination}
                onChange={(event) =>
                  setDestinations(
                    destinations.map((value, i) => (i === index ? event.target.value : value)),
                  )
                }
              />
              <button
                type="button"
                disabled={destinations.length === 1}
                onClick={() => setDestinations(destinations.filter((_, i) => i !== index))}
              >
                Remove
              </button>
            </div>
          ))}
          <button type="button" onClick={() => setDestinations([...destinations, ''])}>
            Add destination
          </button>
          {fields.destinations && (
            <span id={destinationsErrorId} className="error">
              {fields.destinations}
            </span>
          )}
        </fieldset>

        <Field
          label="Start date"
          type="date"
          error={fields.starts_on}
          value={startsOn}
          onChange={(event) => setStartsOn(event.target.value)}
        />
        <Field
          label="End date"
          type="date"
          error={fields.ends_on}
          value={endsOn}
          onChange={(event) => setEndsOn(event.target.value)}
        />
        <Field
          label="Travelers"
          type="number"
          error={fields.travelers}
          value={travelers}
          onChange={(event) => setTravelers(event.target.value)}
        />
        <Field
          label="Budget (USD)"
          inputMode="decimal"
          placeholder="2500.00"
          error={fields.budget_amount}
          value={budget}
          onChange={(event) => setBudget(event.target.value)}
        />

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
