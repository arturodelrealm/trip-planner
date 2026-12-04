import { useId } from 'react'

import type { TripFormValues } from '../lib/tripForm'
import { Field } from './Field'

/** The trip's editable details, with the backend's message next to each field. */
export function TripFields({
  values,
  onChange,
  fields,
}: {
  values: TripFormValues
  onChange: (values: TripFormValues) => void
  fields: Record<string, string>
}) {
  const destinationsErrorId = useId()
  const set = (patch: Partial<TripFormValues>) => onChange({ ...values, ...patch })
  const { destinations } = values
  return (
    <>
      <Field
        label="Trip name"
        error={fields.name}
        value={values.name}
        onChange={(event) => set({ name: event.target.value })}
      />

      <fieldset aria-describedby={fields.destinations ? destinationsErrorId : undefined}>
        <legend>Destinations</legend>
        {destinations.map((destination, index) => (
          <div key={index} className="row">
            <input
              aria-label={`Destination ${index + 1}`}
              value={destination}
              onChange={(event) =>
                set({
                  destinations: destinations.map((value, i) =>
                    i === index ? event.target.value : value,
                  ),
                })
              }
            />
            <button
              type="button"
              disabled={destinations.length === 1}
              onClick={() => set({ destinations: destinations.filter((_, i) => i !== index) })}
            >
              Remove
            </button>
          </div>
        ))}
        <button type="button" onClick={() => set({ destinations: [...destinations, ''] })}>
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
        value={values.starts_on}
        onChange={(event) => set({ starts_on: event.target.value })}
      />
      <Field
        label="End date"
        type="date"
        error={fields.ends_on}
        value={values.ends_on}
        onChange={(event) => set({ ends_on: event.target.value })}
      />
      <Field
        label="Travelers"
        type="number"
        error={fields.travelers}
        value={values.travelers}
        onChange={(event) => set({ travelers: event.target.value })}
      />
      <Field
        label="Budget (USD)"
        inputMode="decimal"
        placeholder="2500.00"
        error={fields.budget_amount}
        value={values.budget_amount}
        onChange={(event) => set({ budget_amount: event.target.value })}
      />
    </>
  )
}
